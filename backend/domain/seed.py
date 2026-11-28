REFERENCE = "REF-TONE-09"
REFERENCE_TWO = "REF-TONE-12"
PRODUCTION = "NORTH-LOT-18"


def fixture_rows():
    for group, pitch in enumerate((1200, 2470, 4350), 1):
        for offset in range(5):
            yield REFERENCE, f"R-{group}-{offset}", pitch + 21 * offset, 175 + group * 98 + 7 * offset, 13 + group
        for offset in range(2):
            yield PRODUCTION, f"N-{group}-{offset}", pitch + 25 + offset * 19, 180 + group * 98 + 12 * offset, 13 + group


def second_reference_rows():
    # 新参考批的低/中/高三簇与旧批的三簇位置互换，拟合后档号会整体重排。
    swapped = (4350, 2470, 1200)
    for group, pitch in enumerate(swapped, 1):
        for offset in range(5):
            yield REFERENCE_TWO, f"S-{group}-{offset}", pitch + 18 * offset, 180 + group * 90 + 6 * offset, 12 + group


def seed(conn):
    conn.execute(
        """INSERT INTO bell_batches VALUES
           (%s,'南曲社区维修队','2026-11-23','reference','sealed'),
           (%s,'南曲社区维修队','2026-11-26','reference','sealed'),
           (%s,'石阶骑行工坊','2026-11-24','production','sealed')
           ON CONFLICT DO NOTHING""", (REFERENCE, REFERENCE_TWO, PRODUCTION),
    )
    rows = list(fixture_rows()) + list(second_reference_rows())
    for batch, serial, pitch, sustain, drop in rows:
        conn.execute("INSERT INTO bells VALUES (%s,%s,'spring','brass') ON CONFLICT DO NOTHING", (serial, batch))
        for position, level in (("bench", 86), ("corridor", 86 - drop)):
            conn.execute(
                "INSERT INTO bell_readings VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (serial, position, pitch, sustain, level),
            )
