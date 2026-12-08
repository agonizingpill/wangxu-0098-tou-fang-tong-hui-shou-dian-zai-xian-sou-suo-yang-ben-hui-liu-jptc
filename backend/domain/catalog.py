"""Publish immutable acceptance rules and query effective revisions."""

from core.errors import DomainError


def effective_points(conn, event_at):
    return conn.execute(
        """SELECT DISTINCT ON (p.code)
                 p.code,p.name,p.district,p.grid_x,p.grid_y,
                 r.id AS revision_id,r.effective_at,r.materials,r.opens,r.closes,r.intake_score,r.active
           FROM drop_points p JOIN drop_revisions r ON r.point_code=p.code
           WHERE r.effective_at <= %s
           ORDER BY p.code,r.effective_at DESC,r.id DESC""",
        (event_at,),
    ).fetchall()


def publish_revision(conn, code, data, actor):
    if not conn.execute("SELECT 1 FROM drop_points WHERE code=%s", (code,)).fetchone():
        raise DomainError(404, "未找到投放点")
    row = conn.execute(
        """INSERT INTO drop_revisions(point_code,effective_at,materials,opens,closes,intake_score,active,published_by)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (point_code,effective_at) DO NOTHING
           RETURNING id,point_code,effective_at,materials,intake_score,active""",
        (
            code, data.effective_at, sorted(material.value for material in data.materials),
            data.opens, data.closes, data.intake_score, data.active, actor,
        ),
    ).fetchone()
    if row is None:
        raise DomainError(409, "同一投放点和生效时间下已有版本")
    return row
