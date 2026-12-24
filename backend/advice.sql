CREATE TABLE IF NOT EXISTS advice_jobs (
 case_id BIGINT UNSIGNED PRIMARY KEY,
 state ENUM('queued','processing','completed','escalated','failed') NOT NULL,
 reason VARCHAR(256), safety VARCHAR(80) NOT NULL DEFAULT 'pending',
 lease_token CHAR(36), lease_until DATETIME(6), attempts INT NOT NULL DEFAULT 0,
 started_at DATETIME(6), retrieved_at DATETIME(6), generated_at DATETIME(6),
 validated_at DATETIME(6), available_at DATETIME(6), acknowledged_at DATETIME(6),
 escalated_at DATETIME(6), advice TEXT, language CHAR(2), sources JSON,
 recheck_required BOOLEAN NOT NULL DEFAULT FALSE,
 INDEX(state,lease_until,case_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS knowledge_versions (
 document_id VARCHAR(90) NOT NULL, version VARCHAR(64) NOT NULL, fingerprint CHAR(64) NOT NULL,
 metadata JSON NOT NULL, active BOOLEAN NOT NULL, indexed_at DATETIME(6) NOT NULL,
 PRIMARY KEY(document_id,version), INDEX(active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
