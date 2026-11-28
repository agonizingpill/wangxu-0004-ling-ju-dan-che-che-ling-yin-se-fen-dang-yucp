from itertools import permutations

from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.intake_service import batch_by_code
from domain.pairing_policy import evaluate

BANDS = (1, 2, 3)
DEFERRED_FKEYS = (
    "SET CONSTRAINTS kit_bells_kit_code_run_id_fkey, "
    "kit_bells_run_id_serial_fkey DEFERRED"
)


def _run_row(conn, run_id, *, lock=False):
    query = (
        "SELECT tr.*, j.status AS job_status FROM tone_runs tr "
        "JOIN jobs j ON j.id = tr.job_id WHERE tr.id=%s"
    )
    if lock:
        query += " FOR UPDATE OF tr"
    row = conn.execute(query, (run_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Tone run not found")
    return row


def _grades_by_serial(conn, run_id, *, lock=False):
    query = "SELECT * FROM tone_grades WHERE run_id=%s"
    if lock:
        query += " FOR UPDATE"
    return {row["serial"]: row for row in conn.execute(query, (run_id,)).fetchall()}


def tally_votes(old_grades, new_grades):
    """同批每枚车铃为自己的新旧档配对投一票，返回 3x3 票数矩阵。"""
    tally = {(old, new): 0 for old in BANDS for new in BANDS}
    voters = 0
    for serial, new_grade in new_grades.items():
        old_grade = old_grades.get(serial)
        if old_grade is None:
            continue
        tally[(old_grade["band"], new_grade["band"])] += 1
        voters += 1
    return tally, voters


def best_matching(tally):
    """枚举三档一一对应的六种配法，取总票最高；并列或有零票配对则不换。"""
    options = []
    for ordering in permutations(BANDS):
        mapping = dict(zip(BANDS, ordering, strict=True))
        total = sum(tally[(old, mapping[old])] for old in BANDS)
        pair_votes = [
            {
                "old_band": old,
                "new_band": mapping[old],
                "votes": tally[(old, mapping[old])],
            }
            for old in BANDS
        ]
        options.append({"total": total, "permutation": mapping, "pairs": pair_votes})
    highest = max(option["total"] for option in options)
    winners = [option for option in options if option["total"] == highest]
    best = winners[0]
    tied = len(winners) > 1
    zero_pair = any(pair["votes"] == 0 for pair in best["pairs"])
    return best, highest, tied, zero_pair


def _active_grading(conn, production_code, *, lock=False):
    query = "SELECT * FROM active_grading WHERE production_code=%s"
    if lock:
        query += " FOR UPDATE"
    row = conn.execute(query, (production_code,)).fetchone()
    if row is None:
        raise DomainError(409, "The production batch has no active grading yet")
    return row


def _pending_kits(conn, run_id):
    return conn.execute(
        "SELECT * FROM teaching_kits WHERE run_id=%s AND sealed_at IS NULL ORDER BY code",
        (run_id,),
    ).fetchall()


def _kit_members(conn, run_id, kit_code, grade_lookup):
    rows = conn.execute(
        "SELECT serial, side FROM kit_bells WHERE run_id=%s AND kit_code=%s ORDER BY side",
        (run_id, kit_code),
    ).fetchall()
    return [(row["side"], grade_lookup.get(row["serial"])) for row in rows]


def _record_blockers(conn, proposal_id, run_id, new_grades):
    blockers = []
    for kit in _pending_kits(conn, run_id):
        members = _kit_members(conn, run_id, kit["code"], new_grades)
        sides = {side: grade for side, grade in members}
        if sides.get("lead") is None or sides.get("echo") is None:
            # 新运行未覆盖盒内铃时无法按新档判定，记为拦换，整批留旧档。
            missing = [
                row["serial"]
                for row in conn.execute(
                    "SELECT serial FROM kit_bells WHERE run_id=%s AND kit_code=%s",
                    (run_id, kit["code"]),
                ).fetchall()
                if row["serial"] not in new_grades
            ]
            problem = {
                "code": "ungraded_bell",
                "detail": "The new grading does not cover kit bell(s): "
                + ", ".join(missing),
            }
        else:
            problem = evaluate(sides["lead"], sides["echo"])
        if problem is not None:
            blockers.append((kit["code"], problem))
    for code, problem in blockers:
        conn.execute(
            "INSERT INTO band_switch_blockers(proposal_id,kit_code,reason_code,reason) "
            "VALUES (%s,%s,%s,%s)",
            (proposal_id, code, problem["code"], problem["detail"]),
        )
    return blockers


def _vote_rows(conn, proposal_id):
    return conn.execute(
        "SELECT old_band,new_band,votes FROM band_switch_votes "
        "WHERE proposal_id=%s ORDER BY old_band,new_band",
        (proposal_id,),
    ).fetchall()


def _describe(conn, proposal):
    votes = _vote_rows(conn, proposal["id"])
    blockers = conn.execute(
        "SELECT kit_code,reason_code,reason FROM band_switch_blockers "
        "WHERE proposal_id=%s ORDER BY kit_code",
        (proposal["id"],),
    ).fetchall()
    return {"proposal": proposal, "votes": votes, "blockers": blockers}


def propose(conn, production_code, new_run_id, actor):
    batch = batch_by_code(conn, production_code, lock=True)
    if batch["lane"] != "production":
        raise DomainError(409, "A tone band switch applies to a production batch")
    active = _active_grading(conn, production_code, lock=True)
    new_run = _run_row(conn, new_run_id)
    if new_run["production_code"] != production_code:
        raise DomainError(409, "The new run must grade the same production batch")
    if (
        new_run["reference_code"]
        == conn.execute(
            "SELECT reference_code FROM tone_runs WHERE id=%s",
            (active["run_id"],),
        ).fetchone()["reference_code"]
    ):
        raise DomainError(409, "The new run must use a different reference batch")
    if new_run["job_status"] != "succeeded":
        raise DomainError(409, "The new tone run has not finished grading yet")
    duplicate = conn.execute(
        "SELECT id FROM band_switch_proposals WHERE production_code=%s AND new_run_id=%s",
        (production_code, new_run_id),
    ).fetchone()
    if duplicate is not None:
        raise DomainError(
            409, "A switch proposal for this reference batch already exists"
        )
    pending = conn.execute(
        "SELECT id FROM band_switch_proposals WHERE production_code=%s AND status='blocked'",
        (production_code,),
    ).fetchone()
    if pending is not None:
        raise DomainError(
            409,
            "An unresolved blocked switch exists for this batch; activate or abandon it first",
        )

    old_grades = _grades_by_serial(conn, active["run_id"], lock=True)
    new_grades = _grades_by_serial(conn, new_run_id, lock=True)
    tally, voters = tally_votes(old_grades, new_grades)
    if voters == 0:
        raise DomainError(409, "No graded bell is shared between the old and new runs")
    best, highest, tied, zero_pair = best_matching(tally)

    # 最高票并列或有配对零票就不换；仍留提案记录，接口可查票数。
    if tied or zero_pair:
        proposal = conn.execute(
            """INSERT INTO band_switch_proposals
               (production_code,old_run_id,new_run_id,requested_by,status,best_votes,best_permutation)
               VALUES (%s,%s,%s,%s,'rejected',%s,%s) RETURNING *""",
            (
                production_code,
                active["run_id"],
                new_run_id,
                actor,
                highest,
                _permutation_json(best),
            ),
        ).fetchone()
        _persist_votes(conn, proposal["id"], tally)
        return _describe(conn, proposal)

    proposal = conn.execute(
        """INSERT INTO band_switch_proposals
           (production_code,old_run_id,new_run_id,requested_by,status,best_votes,best_permutation)
           VALUES (%s,%s,%s,%s,'blocked',%s,%s) RETURNING *""",
        (
            production_code,
            active["run_id"],
            new_run_id,
            actor,
            highest,
            _permutation_json(best),
        ),
    ).fetchone()
    _persist_votes(conn, proposal["id"], tally)
    blockers = _record_blockers(conn, proposal["id"], active["run_id"], new_grades)
    if not blockers:
        proposal = _activate(conn, proposal, new_grades)
    return _describe(conn, proposal)


def activate(conn, proposal_id):
    # 换档中断后按原候选恢复：提案持久化了票数与候选配法，激活只重试同一候选。
    proposal = conn.execute(
        "SELECT * FROM band_switch_proposals WHERE id=%s FOR UPDATE",
        (proposal_id,),
    ).fetchone()
    if proposal is None:
        raise DomainError(404, "Band switch proposal not found")
    if proposal["status"] == "activated":
        return _describe(conn, proposal)
    if proposal["status"] == "rejected":
        raise DomainError(
            409, "The proposal was rejected by the band votes and cannot be activated"
        )
    active = _active_grading(conn, proposal["production_code"], lock=True)
    if active["run_id"] != proposal["old_run_id"]:
        raise DomainError(409, "The active grading changed; this proposal is stale")
    new_grades = _grades_by_serial(conn, proposal["new_run_id"], lock=True)
    proposal = _activate(conn, proposal, new_grades)
    return _describe(conn, proposal)


def _activate(conn, proposal, new_grades):
    # 待发盒有一对按新档不合配盒规矩，整批留旧档。
    # 重新评估前清掉上一轮记录：换档中断后按原候选恢复，拦换清单以本次为准。
    conn.execute(
        "DELETE FROM band_switch_blockers WHERE proposal_id=%s", (proposal["id"],)
    )
    blockers = _record_blockers(
        conn, proposal["id"], proposal["old_run_id"], new_grades
    )
    if blockers:
        return conn.execute(
            "SELECT * FROM band_switch_proposals WHERE id=%s",
            (proposal["id"],),
        ).fetchone()

    # 新档和待发盒一起生效：待发盒随 run_id 迁到新运行，此后照新档装盒和签发。
    # 两条复合外键为 INITIALLY DEFERRED，提交时盒与盒内铃已同时指向新运行。
    conn.execute(DEFERRED_FKEYS)
    conn.execute(
        "UPDATE teaching_kits SET run_id=%s WHERE run_id=%s AND sealed_at IS NULL",
        (proposal["new_run_id"], proposal["old_run_id"]),
    )
    conn.execute(
        "UPDATE kit_bells SET run_id=%s WHERE run_id=%s "
        "AND kit_code IN (SELECT code FROM teaching_kits WHERE sealed_at IS NULL)",
        (proposal["new_run_id"], proposal["old_run_id"]),
    )
    conn.execute(
        """INSERT INTO active_grading(production_code,run_id,switched_at)
           VALUES (%s,%s,now())
           ON CONFLICT (production_code) DO UPDATE SET run_id=EXCLUDED.run_id,
               switched_at=EXCLUDED.switched_at""",
        (proposal["production_code"], proposal["new_run_id"]),
    )
    return conn.execute(
        "UPDATE band_switch_proposals SET status='activated',activated_at=now() "
        "WHERE id=%s RETURNING *",
        (proposal["id"],),
    ).fetchone()


def _permutation_json(best):
    return Jsonb({str(pair["old_band"]): pair["new_band"] for pair in best["pairs"]})


def _persist_votes(conn, proposal_id, tally):
    for (old_band, new_band), votes in sorted(tally.items()):
        conn.execute(
            "INSERT INTO band_switch_votes(proposal_id,old_band,new_band,votes) VALUES (%s,%s,%s,%s)",
            (proposal_id, old_band, new_band, votes),
        )


def describe(conn, proposal_id):
    proposal = conn.execute(
        "SELECT * FROM band_switch_proposals WHERE id=%s",
        (proposal_id,),
    ).fetchone()
    if proposal is None:
        raise DomainError(404, "Band switch proposal not found")
    return _describe(conn, proposal)


def list_for_batch(conn, production_code):
    batch_by_code(conn, production_code)
    proposals = conn.execute(
        "SELECT * FROM band_switch_proposals WHERE production_code=%s ORDER BY id",
        (production_code,),
    ).fetchall()
    return {
        "production_code": production_code,
        "proposals": [_describe(conn, proposal) for proposal in proposals],
    }


def active_grading(conn, production_code):
    batch_by_code(conn, production_code)
    active = conn.execute(
        "SELECT * FROM active_grading WHERE production_code=%s",
        (production_code,),
    ).fetchone()
    if active is None:
        return {"production_code": production_code, "active": None}
    run = _run_row(conn, active["run_id"])
    return {"production_code": production_code, "active": active, "run": run}
