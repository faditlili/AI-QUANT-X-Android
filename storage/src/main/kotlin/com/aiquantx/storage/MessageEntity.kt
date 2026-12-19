package com.aiquantx.storage

import androidx.room.Entity
import androidx.room.ForeignKey
import androidx.room.Index
import androidx.room.PrimaryKey

@Entity(
    tableName = "messages",
    foreignKeys = [ForeignKey(
        entity = ConversationEntity::class,
        parentColumns = ["id"],
        childColumns = ["conversationId"],
        onDelete = ForeignKey.CASCADE
    )],
    indices = [Index("conversationId"), Index(value = ["conversationId", "createdAtEpochMillis"])]
)
data class MessageEntity(
    @PrimaryKey val id: String,
    val conversationId: String,
    val role: String,
    val content: String,
    val createdAtEpochMillis: Long
) {
    init {
        require(role in setOf("user", "assistant", "system")) { "Unsupported message role" }
        require(content.length <= 200_000) { "Message exceeds the local storage limit" }
    }
}
