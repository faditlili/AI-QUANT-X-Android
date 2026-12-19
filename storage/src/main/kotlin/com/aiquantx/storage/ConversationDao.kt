package com.aiquantx.storage

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Transaction
import kotlinx.coroutines.flow.Flow

@Dao
interface ConversationDao {
    @Query("SELECT * FROM conversations ORDER BY updatedAtEpochMillis DESC")
    fun observeAll(): Flow<List<ConversationEntity>>

    @Query("SELECT * FROM conversations WHERE id = :id LIMIT 1")
    suspend fun getConversation(id: String): ConversationEntity?

    @Insert(onConflict = OnConflictStrategy.ABORT)
    suspend fun insertConversation(item: ConversationEntity)

    @Insert(onConflict = OnConflictStrategy.ABORT)
    suspend fun insertMessage(item: MessageEntity)

    @Query("UPDATE conversations SET updatedAtEpochMillis = :updatedAt, title = :title WHERE id = :id")
    suspend fun updateConversation(id: String, updatedAt: Long, title: String): Int

    @Query("SELECT * FROM messages WHERE conversationId = :conversationId ORDER BY createdAtEpochMillis ASC")
    fun observeMessages(conversationId: String): Flow<List<MessageEntity>>

    @Query("SELECT COUNT(*) FROM messages WHERE conversationId = :conversationId")
    suspend fun messageCount(conversationId: String): Int

    @Query("DELETE FROM conversations WHERE id = :id")
    suspend fun deleteConversation(id: String): Int

    @Transaction
    suspend fun createConversationWithFirstMessage(conversation: ConversationEntity, message: MessageEntity) {
        require(conversation.id == message.conversationId) { "Message must belong to the new conversation" }
        insertConversation(conversation)
        insertMessage(message)
    }

    @Transaction
    suspend fun appendMessage(conversationId: String, message: MessageEntity, updatedAt: Long) {
        require(message.conversationId == conversationId) { "Conversation ID mismatch" }
        require(getConversation(conversationId) != null) { "Conversation does not exist" }
        insertMessage(message)
        val conversation = getConversation(conversationId) ?: error("Conversation disappeared")
        updateConversation(conversationId, updatedAt, conversation.title)
    }
}
