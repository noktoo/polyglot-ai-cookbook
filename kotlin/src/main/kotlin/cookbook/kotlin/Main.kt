// Usage (LLM_PROVIDER / LLM_MODEL as in the other languages):
//   mvn -q exec:java -Dexec.args="routing 'Schedule a meeting with Alice tomorrow at 10'"
//   mvn -q exec:java -Dexec.args="stream 'Explain streaming in two sentences'"
//   mvn -q exec:java -Dexec.args="recipe kb-agentic-rag"      # any Java recipe, input from its first fixture
package cookbook.kotlin

import cookbook.Chat
import cookbook.LlmClient
import cookbook.Recipe
import cookbook.workflows.Registry
import kotlinx.coroutines.runBlocking

fun main(args: Array<String>) {
    val llm = LlmClient.create()
    when (args.firstOrNull()) {
        "routing" -> {
            println(
                Recipe.JSON.writerWithDefaultPrettyPrinter().writeValueAsString(
                    Routing.run(
                        llm,
                        args.getOrElse(1) {
                            "Let's schedule a team meeting next Tuesday at 2pm with Alice and Bob"
                        },
                    ),
                ),
            )
        }

        "stream" -> {
            runBlocking {
                val system = Recipe("building-blocks/08-streaming").prompt("system")
                llm.streamTextFlow(system, listOf(Chat.Message.user(args.getOrElse(1) { "What is streaming?" }))).collect { print(it) }
                println()
            }
        }

        "recipe" -> {
            val id = args.getOrNull(1) ?: error("usage: recipe <id>")
            val workflow = Registry.WORKFLOWS[id] ?: error("unknown recipe $id")
            val input = Recipe(Registry.recipePath(id)).cases().first().input()
            println(Recipe.JSON.writerWithDefaultPrettyPrinter().writeValueAsString(workflow.run(llm, input)))
        }

        else -> {
            System.err.println("usage: routing [text] | stream [prompt] | recipe <id>")
        }
    }
}
