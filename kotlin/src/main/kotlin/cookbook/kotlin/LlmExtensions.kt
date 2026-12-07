// Kotlin-friendly entry points to the Java LlmClient: reified structured output and streaming as a Flow.
package cookbook.kotlin

import cookbook.Chat
import cookbook.LlmClient
import cookbook.Recipe
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.trySendBlocking
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.withContext

/** One structured call, mapped to [T] (a `@JvmRecord data class`, so the cookbook's snake_case mapper can build it). */
inline fun <reified T> LlmClient.ask(
    recipe: Recipe,
    system: String,
    user: String,
    schemaName: String,
): T = ask(recipe, system, user, schemaName, T::class.java)

/**
 * The answer as a cold [Flow] of text deltas. The Java client streams with a blocking callback, so the call runs on
 * [Dispatchers.IO]; cancelling the collector makes the next send fail, which ends the provider stream.
 */
fun LlmClient.streamTextFlow(
    system: String,
    messages: List<Chat.Message>,
): Flow<String> =
    channelFlow {
        withContext(Dispatchers.IO) {
            streamText(system, messages) { delta -> trySendBlocking(delta).getOrThrow() }
        }
    }
