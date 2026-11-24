-- 自动赠送灵石名单：名单玩家 @挂机号 发送「接收码」时自动赠送满上限灵石
CREATE TABLE IF NOT EXISTS gift_whitelist (
    id         BIGINT       NOT NULL AUTO_INCREMENT,
    sort_order INT          NOT NULL DEFAULT 0,
    qq         VARCHAR(16)  NOT NULL,
    created_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    updated_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id),
    UNIQUE KEY uq_gift_whitelist_sort (sort_order)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
