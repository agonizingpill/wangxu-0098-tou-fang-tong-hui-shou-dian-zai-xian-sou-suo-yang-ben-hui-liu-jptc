"""Find eligible collection points and persist exactly what was shown."""

from datetime import timedelta, timezone
from json import JSONDecodeError

from redis.exceptions import RedisError

from core.errors import DomainError
from domain.catalog import effective_points
from domain.contracts import Route
from domain.policies import current, fallback_sites
from domain.route_cache import primary_results

LOCAL_ZONE = timezone(timedelta(hours=8))


def eligible(conn, query):
    local = query.event_at.astimezone(LOCAL_ZONE)
    minute = local.hour * 60 + local.minute
    candidates = {}
    for point in effective_points(conn, query.event_at):
        if not point["active"] or query.material.value not in point["materials"]:
            continue
        if not point["opens"] <= minute < point["closes"]:
            continue
        distance = abs(point["grid_x"] - query.grid_x) + abs(point["grid_y"] - query.grid_y)
        if distance <= query.maximum_distance:
            candidates[point["code"]] = {
                "point_code": point["code"], "name": point["name"], "district": point["district"],
                "revision_id": point["revision_id"], "distance": distance, "intake_score": point["intake_score"],
            }
    return candidates


def primary(conn, query):
    ordered = sorted(
        eligible(conn, query).values(),
        key=lambda point: (point["distance"], -point["intake_score"], point["point_code"]),
    )
    return ordered[:query.max_results]


def fallback(conn, query):
    candidates = eligible(conn, query)
    return [
        candidates[code] for code in fallback_sites(conn, query.material.value) if code in candidates
    ][:query.max_results]


def search(conn, query, actor):
    policy = current(conn)
    if policy is None:
        raise DomainError(503, "尚未配置查询策略")
    if policy["mode"] == Route.FALLBACK:
        selected, route, reason = fallback(conn, query), Route.FALLBACK, "policy_override"
    else:
        try:
            selected, reason = primary_results(conn, query, lambda: primary(conn, query))
            route = Route.PRIMARY
        except (RedisError, JSONDecodeError):
            selected, route, reason = fallback(conn, query), Route.FALLBACK, "cache_failure"

    impression = conn.execute(
        """INSERT INTO drop_searches(event_at,material,grid_x,grid_y,max_results,maximum_distance,
                   policy_id,route,route_reason,requested_by)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           RETURNING id,event_at,material,policy_id,route,route_reason""",
        (
            query.event_at, query.material.value, query.grid_x, query.grid_y, query.max_results,
            query.maximum_distance, policy["id"], route.value, reason, actor,
        ),
    ).fetchone()
    for rank, point in enumerate(selected, start=1):
        point["rank"] = rank
        conn.execute(
            """INSERT INTO drop_exposures(search_id,point_code,revision_id,rank,distance)
               VALUES (%s,%s,%s,%s,%s)""",
            (impression["id"], point["point_code"], point["revision_id"], rank, point["distance"]),
        )
    return {"search": impression, "exposures": selected}
