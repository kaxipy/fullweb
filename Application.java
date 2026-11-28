import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * FlowDesk — Standalone Java Backend (JDK 17+ / JDK 25 stdlib)
 *
 * Compile & run:
 *   javac Application.java
 *   java Application
 *
 * Serves index.html, style.css, javascpirt.js and the full /api/* REST API
 * on http://127.0.0.1:8080 (or PORT env variable).
 */
public class Application {

    private static final Path BASE_DIR = Path.of("").toAbsolutePath();
    private static final String SESSION_COOKIE = "flowdesk_java_session";
    private static final SecureRandom RNG = new SecureRandom();

    private static final AtomicInteger NEXT_USER_ID = new AtomicInteger(1);
    private static final AtomicInteger NEXT_TASK_ID = new AtomicInteger(1);
    private static final AtomicInteger NEXT_NOTE_ID = new AtomicInteger(1);
    private static final AtomicInteger NEXT_ACT_ID = new AtomicInteger(1);

    private static final Map<Integer, User> USERS = new ConcurrentHashMap<>();
    private static final Map<String, Integer> SESSIONS = new ConcurrentHashMap<>();
    private static final List<Task> TASKS = Collections.synchronizedList(new ArrayList<>());
    private static final List<Note> NOTES = Collections.synchronizedList(new ArrayList<>());
    private static final List<Activity> ACTIVITIES = Collections.synchronizedList(new ArrayList<>());

    public static void main(String[] args) throws IOException {
        int port = 8080;
        String envPort = System.getenv("PORT");
        if (envPort != null && !envPort.isBlank()) {
            port = Integer.parseInt(envPort.trim());
        } else if (args.length > 0) {
            port = Integer.parseInt(args[0]);
        }

        seedDemoUser();

        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 0);
        server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
        server.createContext("/", Application::handleRequest);
        server.start();

        System.out.println("FlowDesk Java backend running at http://127.0.0.1:" + port);
    }

    private static void handleRequest(HttpExchange ex) throws IOException {
        String method = ex.getRequestMethod().toUpperCase(Locale.ROOT);
        String path = ex.getRequestURI().getPath();

        try {
            if ("GET".equals(method) && "/".equals(path)) {
                sendFile(ex, BASE_DIR.resolve("index.html"), "text/html; charset=utf-8");
            } else if ("GET".equals(method) && "/style.css".equals(path)) {
                sendFile(ex, BASE_DIR.resolve("style.css"), "text/css; charset=utf-8");
            } else if ("GET".equals(method) && "/javascpirt.js".equals(path)) {
                sendFile(ex, BASE_DIR.resolve("javascpirt.js"), "application/javascript; charset=utf-8");
            } else if ("GET".equals(method) && "/api/health".equals(path)) {
                sendJson(ex, 200, "{\"status\":\"ok\",\"engine\":\"java\",\"database\":\"in-memory\",\"timestamp\":" + q(nowIso()) + "}");
            } else if ("GET".equals(method) && "/api/auth/session".equals(path)) {
                User user = currentUser(ex);
                if (user == null) {
                    sendJson(ex, 200, "{\"authenticated\":false,\"user\":null}");
                } else {
                    sendJson(ex, 200, "{\"authenticated\":true,\"user\":" + user.toJson() + "}");
                }
            } else if ("POST".equals(method) && "/api/auth/demo".equals(path)) {
                User demo = findUserByEmail("demo@flowdesk.dev");
                if (demo == null) demo = seedDemoUser();
                String token = createSession(demo.id);
                setSessionCookie(ex, token);
                sendJson(ex, 200, "{\"user\":" + demo.toJson() + "}");
            } else if ("POST".equals(method) && "/api/auth/login".equals(path)) {
                Map<String, String> body = parseFlatJson(readBody(ex));
                String email = body.getOrDefault("email", "").trim().toLowerCase(Locale.ROOT);
                String password = body.getOrDefault("password", "");
                User user = findUserByEmail(email);
                if (user == null || !user.passwordHash.equals(sha256(password))) {
                    sendJson(ex, 401, "{\"detail\":\"Invalid email or password.\"}");
                    return;
                }
                setSessionCookie(ex, createSession(user.id));
                sendJson(ex, 200, "{\"user\":" + user.toJson() + "}");
            } else if ("POST".equals(method) && "/api/auth/register".equals(path)) {
                Map<String, String> body = parseFlatJson(readBody(ex));
                String name = body.getOrDefault("name", "").trim();
                String email = body.getOrDefault("email", "").trim().toLowerCase(Locale.ROOT);
                String password = body.getOrDefault("password", "");
                String role = body.getOrDefault("role_title", "Product Builder").trim();
                if (name.length() < 2 || !email.contains("@") || password.length() < 6) {
                    sendJson(ex, 422, "{\"detail\":\"Provide valid name, email, and 6+ char password.\"}");
                    return;
                }
                if (findUserByEmail(email) != null) {
                    sendJson(ex, 409, "{\"detail\":\"An account with this email already exists.\"}");
                    return;
                }
                User created = new User(NEXT_USER_ID.getAndIncrement(), name, email, sha256(password), role.isEmpty() ? "Product Builder" : role, "dark", nowIso());
                USERS.put(created.id, created);
                TASKS.add(new Task(NEXT_TASK_ID.getAndIncrement(), created.id, "Create your first milestone", "Edit or drag tasks across columns.", "todo", "medium", "Onboarding", "", nowIso(), nowIso()));
                NOTES.add(new Note(NEXT_NOTE_ID.getAndIncrement(), created.id, "Welcome to FlowDesk (Java)", "# Welcome!\n\nPowered by **Java " + System.getProperty("java.version") + "**.", "Welcome", true, "indigo", nowIso(), nowIso()));
                setSessionCookie(ex, createSession(created.id));
                sendJson(ex, 201, "{\"user\":" + created.toJson() + "}");
            } else if ("POST".equals(method) && "/api/auth/logout".equals(path)) {
                ex.getResponseHeaders().add("Set-Cookie", SESSION_COOKIE + "=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax");
                sendJson(ex, 200, "{\"message\":\"Signed out\"}");
            } else if ("PATCH".equals(method) && "/api/auth/preferences".equals(path)) {
                User user = requireUser(ex);
                if (user == null) return;
                Map<String, String> body = parseFlatJson(readBody(ex));
                if (body.containsKey("name") && !body.get("name").isBlank()) user.name = body.get("name").trim();
                if (body.containsKey("role_title")) user.roleTitle = body.get("role_title").trim();
                if (body.containsKey("theme")) user.theme = "light".equals(body.get("theme")) ? "light" : "dark";
                sendJson(ex, 200, "{\"user\":" + user.toJson() + "}");
            } else if ("GET".equals(method) && "/api/dashboard".equals(path)) {
                User user = requireUser(ex);
                if (user == null) return;
                sendJson(ex, 200, buildDashboardJson(user));
            } else if ("GET".equals(method) && "/api/tasks".equals(path)) {
                User user = requireUser(ex);
                if (user == null) return;
                sendJson(ex, 200, "{\"tasks\":" + tasksToJson(user.id) + "}");
            } else if ("POST".equals(method) && "/api/tasks".equals(path)) {
                User user = requireUser(ex);
                if (user == null) return;
                Map<String, String> body = parseFlatJson(readBody(ex));
                String title = body.getOrDefault("title", "").trim();
                if (title.isEmpty()) {
                    sendJson(ex, 400, "{\"detail\":\"Task title cannot be empty.\"}");
                    return;
                }
                Task t = new Task(
                        NEXT_TASK_ID.getAndIncrement(),
                        user.id,
                        title,
                        body.getOrDefault("description", ""),
                        body.getOrDefault("status", "todo"),
                        body.getOrDefault("priority", "medium"),
                        body.getOrDefault("tag", "General"),
                        body.getOrDefault("due_date", ""),
                        nowIso(),
                        nowIso()
                );
                TASKS.add(t);
                logActivity(user.id, "Created", "task", t.title);
                sendJson(ex, 201, "{\"task\":" + t.toJson() + "}");
            } else if (path.startsWith("/api/tasks/")) {
                User user = requireUser(ex);
                if (user == null) return;
                int id = Integer.parseInt(path.substring("/api/tasks/".length()));
                Task task = findTask(user.id, id);
                if (task == null) {
                    sendJson(ex, 404, "{\"detail\":\"Task not found.\"}");
                    return;
                }
                if ("PATCH".equals(method)) {
                    Map<String, String> body = parseFlatJson(readBody(ex));
                    if (body.containsKey("title") && !body.get("title").isBlank()) task.title = body.get("title").trim();
                    if (body.containsKey("description")) task.description = body.get("description");
                    if (body.containsKey("status")) task.status = body.get("status");
                    if (body.containsKey("priority")) task.priority = body.get("priority");
                    if (body.containsKey("tag")) task.tag = body.get("tag");
                    if (body.containsKey("due_date")) task.dueDate = body.get("due_date");
                    task.updatedAt = nowIso();
                    logActivity(user.id, "Updated", "task", task.title);
                    sendJson(ex, 200, "{\"task\":" + task.toJson() + "}");
                } else if ("DELETE".equals(method)) {
                    TASKS.remove(task);
                    logActivity(user.id, "Deleted", "task", task.title);
                    sendJson(ex, 200, "{\"message\":\"Task deleted\"}");
                } else {
                    sendJson(ex, 405, "{\"detail\":\"Method not allowed\"}");
                }
            } else if ("GET".equals(method) && "/api/notes".equals(path)) {
                User user = requireUser(ex);
                if (user == null) return;
                sendJson(ex, 200, "{\"notes\":" + notesToJson(user.id) + "}");
            } else if ("POST".equals(method) && "/api/notes".equals(path)) {
                User user = requireUser(ex);
                if (user == null) return;
                Map<String, String> body = parseFlatJson(readBody(ex));
                String title = body.getOrDefault("title", "").trim();
                if (title.isEmpty()) {
                    sendJson(ex, 400, "{\"detail\":\"Note title cannot be empty.\"}");
                    return;
                }
                Note n = new Note(
                        NEXT_NOTE_ID.getAndIncrement(),
                        user.id,
                        title,
                        body.getOrDefault("content", ""),
                        body.getOrDefault("tag", "Note"),
                        "true".equalsIgnoreCase(body.getOrDefault("pinned", "false")),
                        body.getOrDefault("color", "slate"),
                        nowIso(),
                        nowIso()
                );
                NOTES.add(n);
                logActivity(user.id, "Created", "note", n.title);
                sendJson(ex, 201, "{\"note\":" + n.toJson() + "}");
            } else if (path.startsWith("/api/notes/")) {
                User user = requireUser(ex);
                if (user == null) return;
                int id = Integer.parseInt(path.substring("/api/notes/".length()));
                Note note = findNote(user.id, id);
                if (note == null) {
                    sendJson(ex, 404, "{\"detail\":\"Note not found.\"}");
                    return;
                }
                if ("PATCH".equals(method)) {
                    Map<String, String> body = parseFlatJson(readBody(ex));
                    if (body.containsKey("title") && !body.get("title").isBlank()) note.title = body.get("title").trim();
                    if (body.containsKey("content")) note.content = body.get("content");
                    if (body.containsKey("tag")) note.tag = body.get("tag");
                    if (body.containsKey("pinned")) note.pinned = "true".equalsIgnoreCase(body.get("pinned"));
                    if (body.containsKey("color")) note.color = body.get("color");
                    note.updatedAt = nowIso();
                    logActivity(user.id, "Updated", "note", note.title);
                    sendJson(ex, 200, "{\"note\":" + note.toJson() + "}");
                } else if ("DELETE".equals(method)) {
                    NOTES.remove(note);
                    logActivity(user.id, "Deleted", "note", note.title);
                    sendJson(ex, 200, "{\"message\":\"Note deleted\"}");
                } else {
                    sendJson(ex, 405, "{\"detail\":\"Method not allowed\"}");
                }
            } else if ("GET".equals(method) && "/api/workspace/export".equals(path)) {
                User user = requireUser(ex);
                if (user == null) return;
                ex.getResponseHeaders().add("Content-Disposition", "attachment; filename=\"flowdesk-java-backup.json\"");
                sendJson(ex, 200, "{\"exported_at\":" + q(nowIso()) + ",\"user\":" + user.toJson() + ",\"tasks\":" + tasksToJson(user.id) + ",\"notes\":" + notesToJson(user.id) + "}");
            } else if ("POST".equals(method) && "/api/workspace/reset".equals(path)) {
                User user = requireUser(ex);
                if (user == null) return;
                TASKS.removeIf(t -> t.userId == user.id);
                NOTES.removeIf(n -> n.userId == user.id);
                ACTIVITIES.removeIf(a -> a.userId == user.id);
                seedWorkspaceForUser(user.id);
                sendJson(ex, 200, "{\"message\":\"Workspace restored to sample data.\"}");
            } else {
                sendJson(ex, 404, "{\"detail\":\"Route not found\"}");
            }
        } catch (Exception err) {
            sendJson(ex, 500, "{\"detail\":" + q(err.getMessage() == null ? "Internal server error" : err.getMessage()) + "}");
        }
    }

    private static User seedDemoUser() {
        User demo = new User(NEXT_USER_ID.getAndIncrement(), "Alex Rivera", "demo@flowdesk.dev", sha256("demo1234"), "Lead Full-Stack Engineer", "dark", nowIso());
        USERS.put(demo.id, demo);
        seedWorkspaceForUser(demo.id);
        return demo;
    }

    private static void seedWorkspaceForUser(int userId) {
        String now = nowIso();
        TASKS.add(new Task(NEXT_TASK_ID.getAndIncrement(), userId, "Finalize Java HttpServer API", "Zero-dependency JDK HTTP server running on virtual threads.", "done", "high", "Java", dateOffset(-1), now, now));
        TASKS.add(new Task(NEXT_TASK_ID.getAndIncrement(), userId, "Verify Kanban drag-and-drop", "Sync status transitions back to backend.", "in_progress", "medium", "Frontend", dateOffset(2), now, now));
        TASKS.add(new Task(NEXT_TASK_ID.getAndIncrement(), userId, "Audit security headers", "Confirm HttpOnly session cookie settings.", "todo", "urgent", "Security", dateOffset(4), now, now));
        NOTES.add(new Note(NEXT_NOTE_ID.getAndIncrement(), userId, "Java Backend Notes", "# FlowDesk on Java\n\nRunning on `com.sun.net.httpserver.HttpServer` with virtual threads.", "Java", true, "indigo", now, now));
        logActivity(userId, "Initialized", "workspace", "Java Backend");
    }

    private static String buildDashboardJson(User user) {
        List<Task> userTasks = TASKS.stream().filter(t -> t.userId == user.id).toList();
        List<Note> userNotes = NOTES.stream().filter(n -> n.userId == user.id).toList();
        List<Activity> userActs = ACTIVITIES.stream().filter(a -> a.userId == user.id).toList();

        int total = userTasks.size();
        int done = (int) userTasks.stream().filter(t -> "done".equals(t.status)).count();
        int rate = total == 0 ? 0 : Math.round((done * 100f) / total);
        String today = dateOffset(0);
        int overdue = (int) userTasks.stream().filter(t -> !t.dueDate.isEmpty() && t.dueDate.compareTo(today) < 0 && !"done".equals(t.status)).count();
        int pinned = (int) userNotes.stream().filter(n -> n.pinned).count();

        Map<String, Integer> byStatus = new LinkedHashMap<>();
        byStatus.put("todo", 0);
        byStatus.put("in_progress", 0);
        byStatus.put("review", 0);
        byStatus.put("done", 0);
        Map<String, Integer> byPrio = new LinkedHashMap<>();
        byPrio.put("low", 0);
        byPrio.put("medium", 0);
        byPrio.put("high", 0);
        byPrio.put("urgent", 0);

        for (Task t : userTasks) {
            byStatus.computeIfPresent(t.status, (k, v) -> v + 1);
            byPrio.computeIfPresent(t.priority, (k, v) -> v + 1);
        }

        StringBuilder weekly = new StringBuilder("[");
        for (int offset = 6; offset >= 0; offset--) {
            String d = dateOffset(-offset);
            String label = Instant.now().minus(offset, ChronoUnit.DAYS).atOffset(ZoneOffset.UTC).getDayOfWeek().name().substring(0, 3);
            long count = userTasks.stream().filter(t -> t.updatedAt.startsWith(d)).count()
                    + userNotes.stream().filter(n -> n.updatedAt.startsWith(d)).count();
            if (offset < 6) weekly.append(",");
            weekly.append("{\"date\":").append(q(d)).append(",\"label\":").append(q(label)).append(",\"count\":").append(count).append("}");
        }
        weekly.append("]");

        StringBuilder acts = new StringBuilder("[");
        int limit = Math.min(12, userActs.size());
        for (int i = 0; i < limit; i++) {
            if (i > 0) acts.append(",");
            acts.append(userActs.get(userActs.size() - 1 - i).toJson());
        }
        acts.append("]");

        return "{"
                + "\"user\":" + user.toJson() + ","
                + "\"tasks\":" + tasksToJson(user.id) + ","
                + "\"notes\":" + notesToJson(user.id) + ","
                + "\"activity\":" + acts + ","
                + "\"stats\":{"
                + "\"total_tasks\":" + total + ","
                + "\"completed_tasks\":" + done + ","
                + "\"active_tasks\":" + (total - done) + ","
                + "\"overdue_tasks\":" + overdue + ","
                + "\"total_notes\":" + userNotes.size() + ","
                + "\"pinned_notes\":" + pinned + ","
                + "\"completion_rate\":" + rate + ","
                + "\"by_status\":" + mapToJson(byStatus) + ","
                + "\"by_priority\":" + mapToJson(byPrio) + ","
                + "\"weekly_activity\":" + weekly
                + "}}";
    }

    private static String tasksToJson(int userId) {
        StringBuilder sb = new StringBuilder("[");
        boolean first = true;
        synchronized (TASKS) {
            for (Task t : TASKS) {
                if (t.userId == userId) {
                    if (!first) sb.append(",");
                    sb.append(t.toJson());
                    first = false;
                }
            }
        }
        return sb.append("]").toString();
    }

    private static String notesToJson(int userId) {
        StringBuilder sb = new StringBuilder("[");
        boolean first = true;
        synchronized (NOTES) {
            for (Note n : NOTES) {
                if (n.userId == userId) {
                    if (!first) sb.append(",");
                    sb.append(n.toJson());
                    first = false;
                }
            }
        }
        return sb.append("]").toString();
    }

    private static String mapToJson(Map<String, Integer> map) {
        StringBuilder sb = new StringBuilder("{");
        boolean first = true;
        for (var entry : map.entrySet()) {
            if (!first) sb.append(",");
            sb.append(q(entry.getKey())).append(":").append(entry.getValue());
            first = false;
        }
        return sb.append("}").toString();
    }

    private static User findUserByEmail(String email) {
        return USERS.values().stream().filter(u -> u.email.equals(email)).findFirst().orElse(null);
    }

    private static Task findTask(int userId, int id) {
        synchronized (TASKS) {
            return TASKS.stream().filter(t -> t.userId == userId && t.id == id).findFirst().orElse(null);
        }
    }

    private static Note findNote(int userId, int id) {
        synchronized (NOTES) {
            return NOTES.stream().filter(n -> n.userId == userId && n.id == id).findFirst().orElse(null);
        }
    }

    private static void logActivity(int userId, String action, String entityType, String title) {
        ACTIVITIES.add(new Activity(NEXT_ACT_ID.getAndIncrement(), userId, action, entityType, title, nowIso()));
    }

    private static User currentUser(HttpExchange ex) {
        String cookieHeader = ex.getRequestHeaders().getFirst("Cookie");
        if (cookieHeader == null) return null;
        for (String part : cookieHeader.split(";")) {
            String[] kv = part.trim().split("=", 2);
            if (kv.length == 2 && SESSION_COOKIE.equals(kv[0])) {
                Integer uid = SESSIONS.get(kv[1]);
                return uid == null ? null : USERS.get(uid);
            }
        }
        return null;
    }

    private static User requireUser(HttpExchange ex) throws IOException {
        User u = currentUser(ex);
        if (u == null) {
            sendJson(ex, 401, "{\"detail\":\"Authentication required.\"}");
        }
        return u;
    }

    private static String createSession(int userId) {
        byte[] bytes = new byte[24];
        RNG.nextBytes(bytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        SESSIONS.put(token, userId);
        return token;
    }

    private static void setSessionCookie(HttpExchange ex, String token) {
        ex.getResponseHeaders().add("Set-Cookie", SESSION_COOKIE + "=" + token + "; Path=/; HttpOnly; SameSite=Lax");
    }

    private static void sendFile(HttpExchange ex, Path path, String contentType) throws IOException {
        if (!Files.exists(path)) {
            sendJson(ex, 404, "{\"detail\":\"File not found\"}");
            return;
        }
        byte[] bytes = Files.readAllBytes(path);
        Headers h = ex.getResponseHeaders();
        h.set("Content-Type", contentType);
        ex.sendResponseHeaders(200, bytes.length);
        try (OutputStream os = ex.getResponseBody()) {
            os.write(bytes);
        }
    }

    private static void sendJson(HttpExchange ex, int status, String json) throws IOException {
        byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
        ex.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        ex.sendResponseHeaders(status, bytes.length);
        try (OutputStream os = ex.getResponseBody()) {
            os.write(bytes);
        }
    }

    private static String readBody(HttpExchange ex) throws IOException {
        try (InputStream is = ex.getRequestBody()) {
            return new String(is.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    private static Map<String, String> parseFlatJson(String json) {
        Map<String, String> out = new HashMap<>();
        if (json == null) return out;
        String trimmed = json.trim();
        if (!trimmed.startsWith("{") || !trimmed.endsWith("}")) return out;
        String body = trimmed.substring(1, trimmed.length() - 1).trim();
        int i = 0;
        while (i < body.length()) {
            while (i < body.length() && (body.charAt(i) == ',' || Character.isWhitespace(body.charAt(i)))) i++;
            if (i >= body.length() || body.charAt(i) != '"') break;
            int keyEnd = findStringEnd(body, i + 1);
            String key = unescapeJson(body.substring(i + 1, keyEnd));
            i = keyEnd + 1;
            while (i < body.length() && (body.charAt(i) == ':' || Character.isWhitespace(body.charAt(i)))) i++;
            if (i >= body.length()) break;
            if (body.charAt(i) == '"') {
                int valEnd = findStringEnd(body, i + 1);
                out.put(key, unescapeJson(body.substring(i + 1, valEnd)));
                i = valEnd + 1;
            } else {
                int start = i;
                while (i < body.length() && body.charAt(i) != ',') i++;
                out.put(key, body.substring(start, i).trim());
            }
        }
        return out;
    }

    private static int findStringEnd(String s, int start) {
        for (int i = start; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\') {
                i++;
            } else if (c == '"') {
                return i;
            }
        }
        return s.length();
    }

    private static String unescapeJson(String s) {
        return s.replace("\\n", "\n").replace("\\r", "\r").replace("\\t", "\t").replace("\\\"", "\"").replace("\\\\", "\\");
    }

    private static String q(String s) {
        if (s == null) return "\"\"";
        return "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t") + "\"";
    }

    private static String nowIso() {
        return DateTimeFormatter.ISO_INSTANT.format(Instant.now().truncatedTo(ChronoUnit.SECONDS));
    }

    private static String dateOffset(int days) {
        return Instant.now().plus(days, ChronoUnit.DAYS).atOffset(ZoneOffset.UTC).toLocalDate().toString();
    }

    private static String sha256(String input) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(input.getBytes(StandardCharsets.UTF_8));
            StringBuilder hex = new StringBuilder();
            for (byte b : digest) hex.append(String.format("%02x", b));
            return hex.toString();
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    static class User {
        final int id;
        String name, email, passwordHash, roleTitle, theme, createdAt;

        User(int id, String name, String email, String passwordHash, String roleTitle, String theme, String createdAt) {
            this.id = id;
            this.name = name;
            this.email = email;
            this.passwordHash = passwordHash;
            this.roleTitle = roleTitle;
            this.theme = theme;
            this.createdAt = createdAt;
        }

        String toJson() {
            return "{\"id\":" + id + ",\"name\":" + q(name) + ",\"email\":" + q(email) + ",\"role_title\":" + q(roleTitle) + ",\"theme\":" + q(theme) + ",\"created_at\":" + q(createdAt) + "}";
        }
    }

    static class Task {
        final int id, userId;
        String title, description, status, priority, tag, dueDate, createdAt, updatedAt;

        Task(int id, int userId, String title, String description, String status, String priority, String tag, String dueDate, String createdAt, String updatedAt) {
            this.id = id;
            this.userId = userId;
            this.title = title;
            this.description = description;
            this.status = status;
            this.priority = priority;
            this.tag = tag;
            this.dueDate = dueDate;
            this.createdAt = createdAt;
            this.updatedAt = updatedAt;
        }

        String toJson() {
            return "{\"id\":" + id + ",\"title\":" + q(title) + ",\"description\":" + q(description) + ",\"status\":" + q(status) + ",\"priority\":" + q(priority) + ",\"tag\":" + q(tag) + ",\"due_date\":" + q(dueDate) + ",\"position\":" + id + ",\"created_at\":" + q(createdAt) + ",\"updated_at\":" + q(updatedAt) + "}";
        }
    }

    static class Note {
        final int id, userId;
        String title, content, tag, color, createdAt, updatedAt;
        boolean pinned;

        Note(int id, int userId, String title, String content, String tag, boolean pinned, String color, String createdAt, String updatedAt) {
            this.id = id;
            this.userId = userId;
            this.title = title;
            this.content = content;
            this.tag = tag;
            this.pinned = pinned;
            this.color = color;
            this.createdAt = createdAt;
            this.updatedAt = updatedAt;
        }

        String toJson() {
            return "{\"id\":" + id + ",\"title\":" + q(title) + ",\"content\":" + q(content) + ",\"tag\":" + q(tag) + ",\"pinned\":" + pinned + ",\"color\":" + q(color) + ",\"created_at\":" + q(createdAt) + ",\"updated_at\":" + q(updatedAt) + "}";
        }
    }

    static class Activity {
        final int id, userId;
        final String action, entityType, entityTitle, createdAt;

        Activity(int id, int userId, String action, String entityType, String entityTitle, String createdAt) {
            this.id = id;
            this.userId = userId;
            this.action = action;
            this.entityType = entityType;
            this.entityTitle = entityTitle;
            this.createdAt = createdAt;
        }

        String toJson() {
            return "{\"id\":" + id + ",\"action\":" + q(action) + ",\"entity_type\":" + q(entityType) + ",\"entity_title\":" + q(entityTitle) + ",\"created_at\":" + q(createdAt) + "}";
        }
    }
}
