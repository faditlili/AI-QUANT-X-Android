package com.aiquantx.storage

import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase

/** Preserves all valid messages and refuses to silently discard orphaned rows. */
val MIGRATION_1_2 = object : Migration(1, 2) {
    override fun migrate(db: SupportSQLiteDatabase) {
        val orphanCount = db.query(
            "SELECT COUNT(*) FROM messages m LEFT JOIN conversations c ON c.id = m.conversationId WHERE c.id IS NULL"
        ).use { cursor -> if (cursor.moveToFirst()) cursor.getLong(0) else 0L }
        check(orphanCount == 0L) {
            "Database contains $orphanCount orphan messages; export/repair the database before upgrading"
        }
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS messages_new (
                id TEXT NOT NULL,
                conversationId TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                createdAtEpochMillis INTEGER NOT NULL,
                PRIMARY KEY(id),
                FOREIGN KEY(conversationId) REFERENCES conversations(id) ON UPDATE NO ACTION ON DELETE CASCADE
            )""".trimIndent()
        )
        db.execSQL("INSERT INTO messages_new (id, conversationId, role, content, createdAtEpochMillis) SELECT id, conversationId, role, content, createdAtEpochMillis FROM messages")
        db.execSQL("DROP TABLE messages")
        db.execSQL("ALTER TABLE messages_new RENAME TO messages")
        db.execSQL("CREATE INDEX IF NOT EXISTS index_messages_conversationId ON messages(conversationId)")
        db.execSQL("CREATE INDEX IF NOT EXISTS index_messages_conversationId_createdAtEpochMillis ON messages(conversationId, createdAtEpochMillis)")
    }
}
