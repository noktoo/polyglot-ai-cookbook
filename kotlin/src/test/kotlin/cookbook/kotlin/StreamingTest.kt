package cookbook.kotlin

import cookbook.Chat
import cookbook.MockLlmClient
import cookbook.Recipe
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test

class StreamingTest {
    private val case = Recipe("building-blocks/08-streaming").cases().first()
    private val messages = listOf(Chat.Message.user(case.input().path("prompt").asText()))

    @Test
    fun `collects the deltas of the shared fixture`() =
        runBlocking {
            val deltas = MockLlmClient(case.mock()).streamTextFlow("system", messages).toList()
            assertEquals(case.expect().path("answer").asText(), deltas.joinToString(""))
            assertEquals(case.expect().path("chunks").asInt(), deltas.size)
        }

    @Test
    fun `stops early when the collector has enough`() =
        runBlocking {
            assertEquals("Streaming sends ", MockLlmClient(case.mock()).streamTextFlow("system", messages).first())
        }
}
