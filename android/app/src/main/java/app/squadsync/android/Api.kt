package app.squadsync.android

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

class ApiException(val status: Int, message: String) : Exception(message)

/** Tiny JSON client for the few calls the native screens make (sign in, profile). */
object Api {
    suspend fun call(baseUrl: String, method: String, path: String, token: String? = null,
                     body: JSONObject? = null): JSONObject = withContext(Dispatchers.IO) {
        val connection = try {
            (URL(baseUrl + path).openConnection() as HttpURLConnection).apply {
                requestMethod = method
                connectTimeout = 8000
                readTimeout = 15000
                setRequestProperty("Accept", "application/json")
                if (token != null) setRequestProperty("Authorization", "Bearer $token")
                if (body != null) {
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json")
                    outputStream.use { it.write(body.toString().toByteArray()) }
                }
            }
        } catch (e: IOException) {
            throw unreachable(baseUrl)
        } catch (e: SecurityException) {
            throw unreachable(baseUrl)
        }
        try {
            val status = connection.responseCode
            val text = (if (status in 200..299) connection.inputStream else connection.errorStream)
                ?.bufferedReader()?.use { it.readText() }.orEmpty()
            val json = runCatching { JSONObject(text) }.getOrDefault(JSONObject())
            if (status !in 200..299) throw ApiException(status, errorMessage(json, status))
            json
        } catch (e: IOException) {
            throw unreachable(baseUrl)
        } finally {
            connection.disconnect()
        }
    }

    private fun unreachable(baseUrl: String) = ApiException(
        0, "Can't reach the server at $baseUrl. Check the server address and that the backend is running."
    )

    /** FastAPI errors: {"detail": "text"} or {"detail": [{"msg": "..."}]}. */
    private fun errorMessage(json: JSONObject, status: Int): String {
        json.optJSONArray("detail")?.let { list ->
            return (0 until list.length()).joinToString("; ") { list.optJSONObject(it)?.optString("msg").orEmpty() }
        }
        return json.optString("detail").ifBlank { "Request failed ($status)" }
    }
}
