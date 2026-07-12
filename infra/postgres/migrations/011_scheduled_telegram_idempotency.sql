ALTER TABLE telegram_messages
    ADD COLUMN IF NOT EXISTS notification_key TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_telegram_messages_notification_key
    ON telegram_messages (notification_key)
    WHERE notification_key IS NOT NULL;
