from psycopg.types.json import Jsonb

from core.db import transaction
from domain.seed import PRODUCTION, REFERENCE, REFERENCE_TWO
from domain import tone_runs
from domain.tasks import run as run_job
from scripts.seed_demo import demo


def _seed():
    demo()


def _two_runs():
    with transaction() as conn:
        first = tone_runs.submit(conn, REFERENCE, PRODUCTION, 2)
        second = tone_runs.submit(conn, REFERENCE_TWO, PRODUCTION, 2)
        run_one, run_two = first["run"]["id"], second["run"]["id"]
        job_one, job_two = first["job"]["id"], second["job"]["id"]
    with transaction() as conn:
        result = run_job(
            conn,
            tone_runs.JOB,
            {"reference_code": REFERENCE, "production_code": PRODUCTION},
        )
        conn.execute(
            "UPDATE jobs SET status='succeeded',result=%s,completed_at=now() WHERE id=%s",
            (Jsonb(result), job_one),
        )
        result = run_job(
            conn,
            tone_runs.JOB,
            {"reference_code": REFERENCE_TWO, "production_code": PRODUCTION},
        )
        conn.execute(
            "UPDATE jobs SET status='succeeded',result=%s,completed_at=now() WHERE id=%s",
            (Jsonb(result), job_two),
        )
    return run_one, run_two


def _overwrite_grades(run_id, bands, *, pitch=2400.0, sustain=300.0, distance=0.2):
    with transaction() as conn:
        conn.execute("DELETE FROM tone_grades WHERE run_id=%s", (run_id,))
        for serial, band in bands.items():
            conn.execute(
                "INSERT INTO tone_grades VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (run_id, serial, band, pitch, sustain, 14.0, distance),
            )


def _proposal(client, headers, run_two):
    resp = client.post(
        "/band-switches",
        headers=headers,
        json={"production": PRODUCTION, "new_run_id": run_two},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_happy_path_switch_activates_and_migrates_pending_kits(client, clean_db, auth):
    _seed()
    run_one, run_two = _two_runs()
    # 新档：循环置换 旧1->新2、旧2->新3、旧3->新1，每个配对各两票，共六票无并列无零票
    _overwrite_grades(
        run_two,
        {"N-1-0": 2, "N-1-1": 2, "N-2-0": 3, "N-2-1": 3, "N-3-0": 1, "N-3-1": 1},
    )
    op = auth("operator")
    admin = auth("admin")

    # 待发盒按旧档装一对同档铃
    pack = client.post(
        "/teaching-kits",
        headers=op,
        json={
            "code": "KIT-PENDING-1",
            "run_id": run_one,
            "receiving_shop": "甲教室",
            "lead": "N-1-0",
            "echo": "N-1-1",
        },
    )
    assert pack.status_code == 201, pack.text
    # 已签盒：第二人签发
    assert (
        client.post("/teaching-kits/KIT-PENDING-1/dispatch", headers=admin).status_code
        == 200
    )
    pack2 = client.post(
        "/teaching-kits",
        headers=op,
        json={
            "code": "KIT-PENDING-2",
            "run_id": run_one,
            "receiving_shop": "乙教室",
            "lead": "N-2-0",
            "echo": "N-2-1",
        },
    )
    assert pack2.status_code == 201, pack2.text

    body = _proposal(client, op, run_two)
    assert body["proposal"]["status"] == "activated"
    assert body["proposal"]["best_votes"] == 6
    assert body["blockers"] == []
    assert {v["old_band"]: v["new_band"] for v in body["votes"] if v["votes"]} == {
        1: 2,
        2: 3,
        3: 1,
    }

    # 新档生效：active_grading 指向新运行
    active = client.get(f"/bell-batches/{PRODUCTION}/active-grading", headers=op).json()
    assert active["active"]["run_id"] == run_two

    # 待发盒随新档迁移；已签盒仍查原档（run_id 不变）
    pending = client.get("/teaching-kits/KIT-PENDING-2", headers=op).json()
    sealed = client.get("/teaching-kits/KIT-PENDING-1", headers=op).json()
    assert pending["kit"]["run_id"] == run_two
    assert sealed["kit"]["run_id"] == run_one

    # 此后照新档装盒：旧运行装盒被拒，新运行同档可装（用尚未占盒的 N-3 对，新档同为 1 档）
    stale = client.post(
        "/teaching-kits",
        headers=op,
        json={
            "code": "KIT-STALE-1",
            "run_id": run_one,
            "receiving_shop": "丙教室",
            "lead": "N-3-0",
            "echo": "N-3-1",
        },
    )
    assert stale.status_code == 409
    fresh = client.post(
        "/teaching-kits",
        headers=op,
        json={
            "code": "KIT-FRESH-1",
            "run_id": run_two,
            "receiving_shop": "丙教室",
            "lead": "N-3-0",
            "echo": "N-3-1",
        },
    )
    assert fresh.status_code == 201, fresh.text


def test_blocking_pending_kit_keeps_old_grading_and_is_queryable(
    client, clean_db, auth
):
    _seed()
    run_one, run_two = _two_runs()
    # 新档让旧档同档的一对 N-1-0/N-1-1 变成异档 → 待发盒不合配盒规矩
    _overwrite_grades(
        run_two,
        {"N-1-0": 2, "N-1-1": 1, "N-2-0": 3, "N-2-1": 3, "N-3-0": 1, "N-3-1": 1},
    )
    op = auth("operator")
    client.post(
        "/teaching-kits",
        headers=op,
        json={
            "code": "KIT-BLOCK-1",
            "run_id": run_one,
            "receiving_shop": "甲教室",
            "lead": "N-1-0",
            "echo": "N-1-1",
        },
    )

    body = _proposal(client, op, run_two)
    assert body["proposal"]["status"] == "blocked"
    assert len(body["blockers"]) == 1
    assert body["blockers"][0]["kit_code"] == "KIT-BLOCK-1"
    assert body["blockers"][0]["reason_code"] == "different_band"

    # 整批留旧档
    active = client.get(f"/bell-batches/{PRODUCTION}/active-grading", headers=op).json()
    assert active["active"]["run_id"] == run_one

    # 激活接口可查拦换的盒；再次激活仍被同一待发盒拦住
    again = client.post(f"/band-switches/{body['proposal']['id']}/activate", headers=op)
    assert again.status_code == 200
    assert again.json()["proposal"]["status"] == "blocked"
    assert again.json()["blockers"][0]["kit_code"] == "KIT-BLOCK-1"

    # 把不合规待发盒签掉后（盒已合规化处理：先拆档修正为新档同档对），恢复候选即可激活
    with transaction() as conn:
        conn.execute("DELETE FROM kit_bells WHERE kit_code='KIT-BLOCK-1'")
        conn.execute("DELETE FROM teaching_kits WHERE code='KIT-BLOCK-1'")
    recovered = client.post(
        f"/band-switches/{body['proposal']['id']}/activate", headers=op
    )
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["proposal"]["status"] == "activated"
    active = client.get(f"/bell-batches/{PRODUCTION}/active-grading", headers=op).json()
    assert active["active"]["run_id"] == run_two


def test_tied_votes_reject_switch_without_blockers(client, clean_db, auth):
    _seed()
    run_one, run_two = _two_runs()
    # 票型：(1,1)=2,(2,2)=2,(3,1)=2,(1,2)=2 → 最高票并列且含零票配对
    _overwrite_grades(
        run_two,
        {"N-1-0": 1, "N-1-1": 2, "N-2-0": 2, "N-2-1": 2, "N-3-0": 1, "N-3-1": 1},
    )
    op = auth("operator")
    body = _proposal(client, op, run_two)
    assert body["proposal"]["status"] == "rejected"
    assert body["blockers"] == []
    # 被票否决的提案不能再激活
    resp = client.post(f"/band-switches/{body['proposal']['id']}/activate", headers=op)
    assert resp.status_code == 409
    # 档没换
    active = client.get(f"/bell-batches/{PRODUCTION}/active-grading", headers=op).json()
    assert active["active"]["run_id"] == run_one


def test_zero_vote_pair_rejects_even_with_unique_winner(client, clean_db, auth):
    _seed()
    run_one, run_two = _two_runs()
    # 恒等档对 1->1、2->2 各两票；旧3 两票全投新1，配法 (3,3) 零票
    _overwrite_grades(
        run_two,
        {"N-1-0": 1, "N-1-1": 1, "N-2-0": 2, "N-2-1": 2, "N-3-0": 1, "N-3-1": 1},
    )
    body = _proposal(client, auth("operator"), run_two)
    assert body["proposal"]["status"] == "rejected"
    assert body["proposal"]["best_votes"] == 4


def test_sealed_kits_keep_original_grading_and_do_not_block(client, clean_db, auth):
    _seed()
    run_one, run_two = _two_runs()
    _overwrite_grades(
        run_two,
        {"N-1-0": 2, "N-1-1": 2, "N-2-0": 3, "N-2-1": 3, "N-3-0": 1, "N-3-1": 1},
    )
    op, admin = auth("operator"), auth("admin")
    client.post(
        "/teaching-kits",
        headers=op,
        json={
            "code": "KIT-SEALED-1",
            "run_id": run_one,
            "receiving_shop": "甲教室",
            "lead": "N-1-0",
            "echo": "N-1-1",
        },
    )
    client.post("/teaching-kits/KIT-SEALED-1/dispatch", headers=admin)

    body = _proposal(client, op, run_two)
    # 已签盒不参与拦换检查：无待发盒，直接激活
    assert body["proposal"]["status"] == "activated"
    sealed = client.get("/teaching-kits/KIT-SEALED-1", headers=op).json()
    # 已签盒仍查原档
    assert sealed["kit"]["run_id"] == run_one
    assert sealed["bells"][0]["band"] == 1


def test_proposal_requires_different_reference_and_finished_run(client, clean_db, auth):
    _seed()
    run_one, run_two = _two_runs()
    op = auth("operator")
    # 同一参考批的运行不能作为换参考批候选
    resp = client.post(
        "/band-switches",
        headers=op,
        json={"production": PRODUCTION, "new_run_id": run_one},
    )
    assert resp.status_code == 409
    # 不存在的运行
    resp = client.post(
        "/band-switches",
        headers=op,
        json={"production": PRODUCTION, "new_run_id": 9999},
    )
    assert resp.status_code == 404
    # 重复提案
    ok = client.post(
        "/band-switches",
        headers=op,
        json={"production": PRODUCTION, "new_run_id": run_two},
    )
    assert ok.status_code == 201
    dup = client.post(
        "/band-switches",
        headers=op,
        json={"production": PRODUCTION, "new_run_id": run_two},
    )
    assert dup.status_code == 409


def test_viewer_cannot_propose_switch(client, clean_db, auth):
    _seed()
    _one, run_two = _two_runs()
    resp = client.post(
        "/band-switches",
        headers=auth("viewer"),
        json={"production": PRODUCTION, "new_run_id": run_two},
    )
    assert resp.status_code == 403


def test_batch_listing_and_vote_query_endpoints(client, clean_db, auth):
    _seed()
    run_one, run_two = _two_runs()
    _overwrite_grades(
        run_two,
        {"N-1-0": 2, "N-1-1": 2, "N-2-0": 3, "N-2-1": 3, "N-3-0": 1, "N-3-1": 1},
    )
    op = auth("operator")
    created = _proposal(client, op, run_two)
    pid = created["proposal"]["id"]
    detail = client.get(f"/band-switches/{pid}", headers=auth("viewer")).json()
    assert len(detail["votes"]) == 9  # 3x3 全矩阵可查
    assert sum(v["votes"] for v in detail["votes"]) == 6
    listing = client.get(f"/bell-batches/{PRODUCTION}/band-switches", headers=op).json()
    assert listing["proposals"][0]["proposal"]["id"] == pid


def test_pending_kit_with_ungraded_bell_blocks_switch(client, clean_db, auth):
    _seed()
    run_one, run_two = _two_runs()
    # 新档覆盖全部六枚且配法全胜，但随后删掉待发盒里一枚铃的新档
    _overwrite_grades(
        run_two,
        {"N-1-0": 2, "N-1-1": 2, "N-2-0": 3, "N-2-1": 3, "N-3-0": 1, "N-3-1": 1},
    )
    with transaction() as conn:
        conn.execute(
            "DELETE FROM tone_grades WHERE run_id=%s AND serial='N-2-0'", (run_two,)
        )
    op = auth("operator")
    client.post(
        "/teaching-kits",
        headers=op,
        json={
            "code": "KIT-MISSING-1",
            "run_id": run_one,
            "receiving_shop": "甲教室",
            "lead": "N-2-0",
            "echo": "N-2-1",
        },
    )
    body = _proposal(client, op, run_two)
    assert body["proposal"]["status"] == "blocked"
    assert body["blockers"][0]["kit_code"] == "KIT-MISSING-1"
    assert body["blockers"][0]["reason_code"] == "ungraded_bell"
    active = client.get(f"/bell-batches/{PRODUCTION}/active-grading", headers=op).json()
    assert active["active"]["run_id"] == run_one


def test_second_proposal_rejected_while_blocked_one_is_open(client, clean_db, auth):
    _seed()
    run_one, run_two = _two_runs()
    _overwrite_grades(
        run_two,
        {"N-1-0": 2, "N-1-1": 1, "N-2-0": 3, "N-2-1": 3, "N-3-0": 1, "N-3-1": 1},
    )
    op = auth("operator")
    client.post(
        "/teaching-kits",
        headers=op,
        json={
            "code": "KIT-BLOCK-9",
            "run_id": run_one,
            "receiving_shop": "甲教室",
            "lead": "N-1-0",
            "echo": "N-1-1",
        },
    )
    first = _proposal(client, op, run_two)
    assert first["proposal"]["status"] == "blocked"
    # 同一新运行的重复提案、以及拦换未决期间的任何新提案都被拒绝
    again = client.post(
        "/band-switches",
        headers=op,
        json={"production": PRODUCTION, "new_run_id": run_two},
    )
    assert again.status_code == 409
