-- SnowLuma Web 初始 schema（兼容 MySQL 5.7：InnoDB / utf8mb4 / 无 CHECK 约束）
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INT          NOT NULL,
    applied_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS app_users (
    id                   BIGINT       NOT NULL AUTO_INCREMENT,
    username             VARCHAR(64)  NOT NULL,
    password_hash        VARCHAR(255) NOT NULL,
    role                 VARCHAR(16)  NOT NULL,
    is_active            TINYINT(1)   NOT NULL DEFAULT 1,
    must_change_password TINYINT(1)   NOT NULL DEFAULT 0,
    failed_count         INT          NOT NULL DEFAULT 0,
    locked_until         DATETIME(3)  NULL,
    last_login_at        DATETIME(3)  NULL,
    created_at           DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    updated_at           DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id),
    UNIQUE KEY uq_app_users_username (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS web_sessions (
    id           BIGINT       NOT NULL AUTO_INCREMENT,
    token_hash   CHAR(64)     NOT NULL,
    user_id      BIGINT       NOT NULL,
    csrf_token   VARCHAR(64)  NOT NULL,
    created_at   DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    last_seen_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    idle_expires_at  DATETIME(3) NOT NULL,
    absolute_expires_at DATETIME(3) NOT NULL,
    revoked_at   DATETIME(3)  NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_web_sessions_token (token_hash),
    KEY idx_web_sessions_user (user_id),
    KEY idx_web_sessions_expiry (absolute_expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- singleton 主配置：id 恒为 1，version 每次保存自增（乐观锁）
CREATE TABLE IF NOT EXISTS bot_settings (
    id          BIGINT      NOT NULL,
    version     INT         NOT NULL DEFAULT 1,
    updated_by  VARCHAR(64) NULL,
    updated_at  DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bot_setting_values (
    setting_id BIGINT       NOT NULL,
    field_name VARCHAR(64)  NOT NULL,
    field_value TEXT        NULL,
    is_secret  TINYINT(1)   NOT NULL DEFAULT 0,
    updated_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (setting_id, field_name),
    CONSTRAINT fk_bsv_setting FOREIGN KEY (setting_id) REFERENCES bot_settings (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS dual_partners (
    id         BIGINT       NOT NULL AUTO_INCREMENT,
    sort_order INT          NOT NULL DEFAULT 0,
    dao_id     VARCHAR(64)  NOT NULL,
    count      INT          NOT NULL,
    created_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    updated_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id),
    UNIQUE KEY uq_dual_partners_sort (sort_order)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS custom_commands (
    id         BIGINT       NOT NULL AUTO_INCREMENT,
    sort_order INT          NOT NULL DEFAULT 0,
    time       VARCHAR(5)   NOT NULL,
    command    VARCHAR(255) NOT NULL,
    count      INT          NOT NULL DEFAULT 1,
    `interval` INT          NOT NULL DEFAULT 0,
    enabled    TINYINT(1)   NOT NULL DEFAULT 1,
    updated_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id),
    UNIQUE KEY uq_custom_commands_sort (sort_order)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS captcha_ai_providers (
    id         BIGINT       NOT NULL AUTO_INCREMENT,
    sort_order INT          NOT NULL DEFAULT 0,
    name       VARCHAR(64)  NOT NULL,
    api_key_enc VARBINARY(512) NOT NULL,
    base_url   VARCHAR(255) NOT NULL,
    model      VARCHAR(128) NOT NULL,
    enabled    TINYINT(1)   NOT NULL DEFAULT 1,
    created_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    updated_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id),
    UNIQUE KEY uq_captcha_providers_sort (sort_order)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS captcha_ai_settings (
    id                   BIGINT      NOT NULL,
    enabled              TINYINT(1)  NOT NULL DEFAULT 1,
    timeout              INT         NOT NULL DEFAULT 60,
    confidence_threshold DECIMAL(3,2) NOT NULL DEFAULT 0.80,
    click_action         VARCHAR(64) NOT NULL DEFAULT 'click_inline_keyboard_button',
    updated_at           DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS audit_logs (
    id         BIGINT       NOT NULL AUTO_INCREMENT,
    actor      VARCHAR(64)  NOT NULL,
    event      VARCHAR(64)  NOT NULL,
    target     VARCHAR(128) NULL,
    result     VARCHAR(16)  NOT NULL,
    source_ip  VARCHAR(64)  NULL,
    detail     TEXT         NULL,
    created_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id),
    KEY idx_audit_created (created_at),
    KEY idx_audit_event (event)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS runtime_events (
    id         BIGINT       NOT NULL AUTO_INCREMENT,
    kind       VARCHAR(32)  NOT NULL,
    summary    VARCHAR(255) NOT NULL,
    created_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id),
    KEY idx_runtime_events_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
