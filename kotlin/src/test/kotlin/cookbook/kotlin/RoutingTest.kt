package cookbook.kotlin

import com.fasterxml.jackson.databind.JsonNode
import cookbook.MockLlmClient
import cookbook.Recipe
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.TestFactory

/** The Kotlin port must pass the same shared fixtures as every other language. */
class RoutingTest {
    @TestFactory
    fun `routing matches the shared fixtures`(): List<DynamicTest> =
        Recipe("workflows/02-routing").cases().map { case ->
            DynamicTest.dynamicTest(case.id()) {
                val input = case.input()
                val result = Routing.run(MockLlmClient(case.mock()), input.path("user_input").asText(), input.path("today").asText())
                assertSubset(case.expect(), Recipe.JSON.valueToTree(result), "$")
            }
        }
}

/** Fixture rule: every field in [expected] must match; extra fields in [actual] are fine. */
fun assertSubset(
    expected: JsonNode,
    actual: JsonNode?,
    path: String,
) {
    when {
        expected.isObject -> {
            assertTrue(actual != null && actual.isObject, "$path: expected an object, got $actual")
            expected.properties().forEach { (key, value) -> assertSubset(value, actual!!.get(key), "$path.$key") }
        }

        expected.isArray -> {
            assertTrue(actual != null && actual.isArray && actual.size() == expected.size(), "$path: expected $expected, got $actual")
            expected.forEachIndexed { i, item -> assertSubset(item, actual!!.get(i), "$path[$i]") }
        }

        expected.isNumber -> {
            assertEquals(expected.doubleValue(), actual?.doubleValue(), "$path")
        }

        expected.isNull -> {
            assertTrue(actual == null || actual.isNull, "$path: expected null, got $actual")
        }

        else -> {
            assertEquals(expected, actual, "$path")
        }
    }
}
