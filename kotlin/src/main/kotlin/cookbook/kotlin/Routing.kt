// 02 · Routing in idiomatic Kotlin: the same assets and fixtures as every other language.
// Spec: recipes/workflows/02-routing
package cookbook.kotlin

import cookbook.LlmClient
import cookbook.Recipe
import java.net.URLEncoder
import java.nio.charset.StandardCharsets

@JvmRecord data class RouteDecision(
    val requestType: String,
    val confidenceScore: Double,
    val description: String,
)

@JvmRecord data class NewEventDetails(
    val name: String,
    val date: String,
    val durationMinutes: Int,
    val participants: List<String>,
)

@JvmRecord data class Change(
    val field: String,
    val newValue: String,
)

@JvmRecord data class ModifyEventDetails(
    val eventIdentifier: String,
    val changes: List<Change>,
    val participantsToAdd: List<String>,
    val participantsToRemove: List<String>,
)

@JvmRecord data class CalendarResponse(
    val success: Boolean,
    val message: String,
    val calendarLink: String,
)

@JvmRecord data class RoutingResult(
    val status: String,
    val route: RouteDecision,
    val details: Any?,
    val response: CalendarResponse?,
)

@JvmRecord data class RoutingConfig(
    val confidenceThreshold: Double,
)

/** What the router decided, as a closed set: the compiler checks that every case is handled. */
sealed interface Route {
    data class NewEvent(
        val details: NewEventDetails,
    ) : Route

    data class ModifyEvent(
        val details: ModifyEventDetails,
    ) : Route

    data object LowConfidence : Route

    data object Unsupported : Route
}

object Routing {
    private val recipe = Recipe("workflows/02-routing")

    fun run(
        llm: LlmClient,
        userInput: String,
        today: String = Recipe.todayText(),
    ): RoutingResult {
        val decision = llm.ask<RouteDecision>(recipe, recipe.prompt("route.system"), userInput, "calendar_request_type")
        return when (val route = route(llm, decision, mapOf("today" to today))) {
            is Route.NewEvent -> {
                with(route.details) {
                    RoutingResult(
                        "handled",
                        decision,
                        this,
                        CalendarResponse(
                            success = true,
                            message = "Created new event '$name' for $date with ${participants.joinToString(", ")}",
                            calendarLink = "calendar://new?event=${encode(name)}",
                        ),
                    )
                }
            }

            is Route.ModifyEvent -> {
                with(route.details) {
                    RoutingResult(
                        "handled",
                        decision,
                        this,
                        CalendarResponse(
                            success = true,
                            message = "Modified event '$eventIdentifier' with the requested changes",
                            calendarLink = "calendar://modify?event=${encode(eventIdentifier)}",
                        ),
                    )
                }
            }

            Route.LowConfidence -> {
                RoutingResult("low_confidence", decision, null, null)
            }

            Route.Unsupported -> {
                RoutingResult("unsupported", decision, null, null)
            }
        }
    }

    private fun route(
        llm: LlmClient,
        decision: RouteDecision,
        vars: Map<String, String>,
    ): Route =
        when {
            decision.confidenceScore < recipe.config(RoutingConfig::class.java).confidenceThreshold -> {
                Route.LowConfidence
            }

            decision.requestType == "new_event" -> {
                Route.NewEvent(llm.ask(recipe, recipe.prompt("new_event.system", vars), decision.description, "new_event_details"))
            }

            decision.requestType == "modify_event" -> {
                Route.ModifyEvent(llm.ask(recipe, recipe.prompt("modify_event.system", vars), decision.description, "modify_event_details"))
            }

            else -> {
                Route.Unsupported
            }
        }

    /** RFC 3986 percent encoding: URLEncoder does form encoding, so spaces must become %20, not +. */
    private fun encode(value: String) = URLEncoder.encode(value, StandardCharsets.UTF_8).replace("+", "%20")
}
