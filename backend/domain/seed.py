"""Install a fictional river district acceptance network and fallback orders."""


def seed(conn):
    for row in (
        ("RIVER", "河埠分类角", "纱河片区", 10, 10),
        ("CANAL", "运河再生亭", "纱河片区", 12, 12),
        ("RING", "环桥代收站", "河环片区", 15, 14),
        ("DEPOT", "东库纸品站", "河环片区", 11, 10),
        ("NIGHT", "夜值互助点", "纱河片区", 11, 11),
    ):
        conn.execute(
            """INSERT INTO drop_points(code,name,district,grid_x,grid_y)
               VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            row,
        )
    for code, materials, opens, closes, score, active in (
        ("RIVER", ["glass", "paper"], 480, 1080, 81, True),
        ("CANAL", ["glass", "fabric"], 540, 1140, 64, True),
        ("RING", ["glass", "metal"], 480, 960, 73, True),
        ("DEPOT", ["paper"], 480, 1140, 60, True),
        ("NIGHT", ["glass"], 1080, 1380, 90, True),
    ):
        conn.execute(
            """INSERT INTO drop_revisions(point_code,effective_at,materials,opens,closes,intake_score,active)
               VALUES (%s,'2026-12-01T00:00:00+08:00',%s,%s,%s,%s,%s)
               ON CONFLICT (point_code,effective_at) DO NOTHING""",
            (code, materials, opens, closes, score, active),
        )
    for row in (
        ("glass", 1, "CANAL"),
        ("glass", 2, "RING"),
        ("paper", 1, "DEPOT"),
        ("fabric", 1, "CANAL"),
        ("metal", 1, "RING"),
    ):
        conn.execute(
            """INSERT INTO fallback_rules(material,position,point_code)
               VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
            row,
        )
    conn.execute("SELECT pg_advisory_xact_lock(773918)")
    conn.execute(
        """INSERT INTO serving_policies(mode,rationale)
           SELECT 'primary','初版启用附近投放点检索'
           WHERE NOT EXISTS (SELECT 1 FROM serving_policies)""",
    )
