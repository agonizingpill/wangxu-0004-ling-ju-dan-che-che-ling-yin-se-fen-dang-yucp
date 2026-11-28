-- 换参考批：生产批当前生效的分档运行，以及新旧档配对投票与拦换记录
CREATE TABLE active_grading (
    production_code text PRIMARY KEY REFERENCES bell_batches(code),
    run_id bigint NOT NULL UNIQUE REFERENCES tone_runs(id),
    switched_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO active_grading(production_code, run_id, switched_at)
SELECT tr.production_code, tr.id, tr.requested_at
FROM tone_runs tr
JOIN jobs j ON j.id = tr.job_id AND j.status = 'succeeded'
WHERE tr.id = (
    SELECT max(id) FROM tone_runs WHERE production_code = tr.production_code
)
ON CONFLICT DO NOTHING;

CREATE TABLE band_switch_proposals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    production_code text NOT NULL REFERENCES bell_batches(code),
    old_run_id bigint NOT NULL REFERENCES tone_runs(id),
    new_run_id bigint NOT NULL REFERENCES tone_runs(id),
    requested_by bigint NOT NULL REFERENCES users(id),
    requested_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL CHECK (status IN ('blocked', 'rejected', 'activated')),
    best_votes integer NOT NULL CHECK (best_votes >= 0),
    best_permutation jsonb NOT NULL,
    activated_at timestamptz,
    CHECK (old_run_id <> new_run_id),
    CHECK ((status = 'activated') = (activated_at IS NOT NULL)),
    UNIQUE (production_code, new_run_id)
);
CREATE UNIQUE INDEX one_open_switch_per_production
    ON band_switch_proposals(production_code)
    WHERE status = 'blocked';

CREATE TABLE band_switch_votes (
    proposal_id bigint NOT NULL REFERENCES band_switch_proposals(id) ON DELETE CASCADE,
    old_band smallint NOT NULL CHECK (old_band BETWEEN 1 AND 3),
    new_band smallint NOT NULL CHECK (new_band BETWEEN 1 AND 3),
    votes integer NOT NULL CHECK (votes >= 0),
    PRIMARY KEY (proposal_id, old_band, new_band)
);

CREATE TABLE band_switch_blockers (
    proposal_id bigint NOT NULL REFERENCES band_switch_proposals(id) ON DELETE CASCADE,
    kit_code text NOT NULL,
    reason_code text NOT NULL,
    reason text NOT NULL,
    PRIMARY KEY (proposal_id, kit_code)
);

-- 待发盒随生效分档整体迁移到新运行，盒与盒内铃要在同一事务里一起改 run_id，
-- 因此把两条复合外键改为提交时才校验。
ALTER TABLE kit_bells
    DROP CONSTRAINT kit_bells_kit_code_run_id_fkey,
    ADD CONSTRAINT kit_bells_kit_code_run_id_fkey
        FOREIGN KEY (kit_code, run_id) REFERENCES teaching_kits(code, run_id)
        DEFERRABLE INITIALLY DEFERRED,
    DROP CONSTRAINT kit_bells_run_id_serial_fkey,
    ADD CONSTRAINT kit_bells_run_id_serial_fkey
        FOREIGN KEY (run_id, serial) REFERENCES tone_grades(run_id, serial)
        DEFERRABLE INITIALLY DEFERRED;
