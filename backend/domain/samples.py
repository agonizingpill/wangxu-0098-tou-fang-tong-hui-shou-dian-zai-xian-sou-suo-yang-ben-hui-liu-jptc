"""Build immutable event-time samples from exact exposure versions."""

from core.errors import DomainError
from core.jobs import enqueue


def queue_window(conn, data, actor):
    run = conn.execute(
        """INSERT INTO sample_runs(starts_at,ends_at,label_cutoff,created_by)
           VALUES (%s,%s,%s,%s) RETURNING id,state""",
        (data.starts_at, data.ends_at, data.label_cutoff, actor),
    ).fetchone()
    return {**run, "job": enqueue(conn, "build_drop_samples", {"run": run["id"]})}


def search_run(conn, run_id, *, lock=False):
    query = "SELECT * FROM sample_runs WHERE id=%s"
    run = conn.execute(query + (" FOR UPDATE" if lock else ""), (run_id,)).fetchone()
    if run is None:
        raise DomainError(404, "未找到样本窗口")
    return run


def populate(conn, run_id):
    run = search_run(conn, run_id, lock=True)
    if run["state"] != "queued":
        raise DomainError(409, "窗口已经生成")
    # The label selection sorts the whole window; give the transaction enough
    # work memory to keep the DISTINCT ON sort in memory for 31-day / 200k
    # exposure windows.  SET LOCAL is rolled back at transaction end.
    conn.execute("SET LOCAL work_mem = '32MB'")
    inserted = conn.execute(
        """WITH chosen AS (
             SELECT DISTINCT ON (e.search_id,e.point_code)
                    e.search_id,e.point_code,e.revision_id,e.rank,e.distance,
                    s.event_at,s.material,s.route,s.policy_id,s.grid_x,s.grid_y,
                    f.id AS feedback_id,f.observed_at,f.outcome,
                    r.intake_score,r.opens,r.closes,r.materials,r.effective_at
             FROM drop_searches s JOIN drop_exposures e ON e.search_id=s.id
                  JOIN drop_feedback f ON f.search_id=e.search_id AND f.point_code=e.point_code
                     AND f.revision_id=e.revision_id
                  JOIN drop_revisions r ON r.id=e.revision_id AND r.point_code=e.point_code
             WHERE s.event_at >= %s AND s.event_at < %s AND f.observed_at <= %s
                   AND r.effective_at <= s.event_at
             ORDER BY e.search_id,e.point_code,f.observed_at DESC,f.id DESC
           )
           INSERT INTO drop_samples(run_id,search_id,point_code,revision_id,feedback_id,
                                    feature_time,label_time,outcome,features)
           SELECT %s,search_id,point_code,revision_id,feedback_id,event_at,observed_at,outcome,
                  jsonb_build_object('material',material,'route',route,'policy_id',policy_id,
                      'rank',rank,'distance',distance,'grid_x',grid_x,'grid_y',grid_y,
                      'intake_score',intake_score,'opens',opens,'closes',closes,
                      'accepted_materials',materials,'revision_effective_at',effective_at)
           FROM chosen""",
        (run["starts_at"], run["ends_at"], run["label_cutoff"], run_id),
    ).rowcount
    conn.execute(
        "UPDATE sample_runs SET state='ready',sample_count=%s WHERE id=%s",
        (inserted, run_id),
    )
    return {"run_id": run_id, "state": "ready", "sample_count": inserted}


def read_samples(conn, run_id, limit, offset):
    run = search_run(conn, run_id)
    if run["state"] == "queued":
        return {"run": run, "samples": [], "offset": offset, "limit": limit}
    rows = conn.execute(
        """SELECT search_id,point_code,revision_id,feedback_id,feature_time,label_time,outcome,features
           FROM drop_samples WHERE run_id=%s ORDER BY search_id,point_code LIMIT %s OFFSET %s""",
        (run_id, limit, offset),
    ).fetchall()
    return {"run": run, "samples": rows, "offset": offset, "limit": limit}
