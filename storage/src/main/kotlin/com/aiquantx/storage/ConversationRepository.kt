package com.aiquantx.storage

import kotlinx.coroutines.flow.Flow
import java.util.UUID

class ConversationRepository(private val dao: ConversationDao) {
    fun observeConversations(): Flow<List<ConversationEntity>> = dao.observeAll()
    fun observeMessages(conversationId: String): Flow<List<MessageEntity>> = dao.observeMessages(conversationId)

    suspend fun create(modelId: String, firstPrompt: String): String {
        require(modelId.isNotBlank())
        require(firstPrompt.isNotBlank())
        val now = System.currentTimeMillis()
        val id = UUID.randomUUID().toString()
        val title = firstPrompt.trim().replace(Regex("\\s+"), " ").take(64)
        dao.createConversationWithFirstMessage(
            ConversationEntity(id, modelId, title, now, now),
            MessageEntity(UUID.randomUUID().toString(), id, "user", firstPrompt.trim(), now)
        )
        return id
    }

    suspend fun append(conversationId: String, role: String, content: String) {
        require(role in setOf("user", "assistant", "system"))
        require(content.isNotBlank())
        val now = System.currentTimeMillis()
        dao.appendMessage(conversationId, MessageEntity(UUID.randomUUID().toString(), conversationId, role, content, now), now)
    }

    suspend fun delete(conversationId: String) {
        dao.deleteConversation(conversationId)
    }
}
