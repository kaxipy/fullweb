<?php
/**
 * FlowDesk — PHP 8+ Backend sharing flowdesk.db (SQLite via PDO)
 *
 * Run with PHP's built-in development server:
 *   php -S 127.0.0.1:8085 index.php
 */

declare(strict_types=1);

$uri = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH);
$method = strtoupper($_SERVER['REQUEST_METHOD'] ?? 'GET');

// Serve static frontend files
if ($method === 'GET' && $uri === '/') {
    header('Content-Type: text/html; charset=utf-8');
    readfile(__DIR__ . '/index.html');
    exit;
}
if ($method === 'GET' && $uri === '/style.css') {
    header('Content-Type: text/css; charset=utf-8');
    readfile(__DIR__ . '/style.css');
    exit;
}
if ($method === 'GET' && $uri === '/javascpirt.js') {
    header('Content-Type: application/javascript; charset=utf-8');
    readfile(__DIR__ . '/javascpirt.js');
    exit;
}

header('Content-Type: application/json; charset=utf-8');
session_start();

$pdo = new PDO('sqlite:' . __DIR__ . '/flowdesk.db');
$pdo->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);
$pdo->setAttribute(PDO::ATTR_DEFAULT_FETCH_MODE, PDO::FETCH_ASSOC);

function json_out(int $code, array $data): never {
    http_response_code($code);
    echo json_encode($data, JSON_UNESCAPED_SLASHES);
    exit;
}

function json_body(): array {
    $raw = file_get_contents('php://input');
    $decoded = json_decode($raw ?: '{}', true);
    return is_array($decoded) ? $decoded : [];
}

function now_iso(): string {
    return gmdate('Y-m-d\TH:i:s\Z');
}

function current_user(PDO $pdo): ?array {
    $uid = $_SESSION['user_id'] ?? null;
    if (!$uid) return null;
    $stmt = $pdo->prepare('SELECT id, name, email, role_title, theme, created_at FROM users WHERE id = ?');
    $stmt->execute([$uid]);
    return $stmt->fetch() ?: null;
}

function require_user(PDO $pdo): array {
    $u = current_user($pdo);
    if (!$u) json_out(401, ['detail' => 'Authentication required.']);
    return $u;
}

if ($method === 'GET' && $uri === '/api/health') {
    $pdo->query('SELECT 1');
    json_out(200, ['status' => 'ok', 'engine' => 'php', 'database' => 'sqlite', 'timestamp' => now_iso()]);
}

if ($method === 'GET' && $uri === '/api/auth/session') {
    $u = current_user($pdo);
    json_out(200, ['authenticated' => $u !== null, 'user' => $u]);
}

if ($method === 'POST' && $uri === '/api/auth/demo') {
    $stmt = $pdo->prepare('SELECT id, name, email, role_title, theme, created_at FROM users WHERE email = ?');
    $stmt->execute(['demo@flowdesk.dev']);
    $u = $stmt->fetch();
    if (!$u) json_out(404, ['detail' => 'Demo user not initialized yet.']);
    $_SESSION['user_id'] = (int)$u['id'];
    json_out(200, ['user' => $u]);
}

if ($method === 'POST' && $uri === '/api/auth/logout') {
    $_SESSION = [];
    session_destroy();
    json_out(200, ['message' => 'Signed out']);
}

if ($method === 'GET' && $uri === '/api/dashboard') {
    $u = require_user($pdo);
    $uid = (int)$u['id'];

    $tStmt = $pdo->prepare('SELECT * FROM tasks WHERE user_id = ? ORDER BY position ASC, id DESC');
    $tStmt->execute([$uid]);
    $tasks = $tStmt->fetchAll();

    $nStmt = $pdo->prepare('SELECT * FROM notes WHERE user_id = ? ORDER BY pinned DESC, updated_at DESC');
    $nStmt->execute([$uid]);
    $notes = array_map(function ($n) {
        $n['pinned'] = (bool)$n['pinned'];
        return $n;
    }, $nStmt->fetchAll());

    $aStmt = $pdo->prepare('SELECT * FROM activity_log WHERE user_id = ? ORDER BY id DESC LIMIT 12');
    $aStmt->execute([$uid]);
    $activity = $aStmt->fetchAll();

    $done = count(array_filter($tasks, fn($t) => $t['status'] === 'done'));
    $total = count($tasks);
    $byPrio = ['low' => 0, 'medium' => 0, 'high' => 0, 'urgent' => 0];
    foreach ($tasks as $t) {
        if (isset($byPrio[$t['priority']])) $byPrio[$t['priority']]++;
    }

    json_out(200, [
        'user' => $u,
        'tasks' => $tasks,
        'notes' => $notes,
        'activity' => $activity,
        'stats' => [
            'total_tasks' => $total,
            'completed_tasks' => $done,
            'active_tasks' => $total - $done,
            'overdue_tasks' => 0,
            'total_notes' => count($notes),
            'pinned_notes' => count(array_filter($notes, fn($n) => $n['pinned'])),
            'completion_rate' => $total > 0 ? round(($done / $total) * 100) : 0,
            'by_priority' => $byPrio,
            'weekly_activity' => [],
        ],
    ]);
}

if ($uri === '/api/tasks' && $method === 'POST') {
    $u = require_user($pdo);
    $body = json_body();
    $title = trim((string)($body['title'] ?? ''));
    if ($title === '') json_out(400, ['detail' => 'Task title cannot be empty.']);
    $now = now_iso();
    $stmt = $pdo->prepare('INSERT INTO tasks (user_id, title, description, status, priority, tag, due_date, position, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)');
    $stmt->execute([
        (int)$u['id'],
        $title,
        trim((string)($body['description'] ?? '')),
        $body['status'] ?? 'todo',
        $body['priority'] ?? 'medium',
        trim((string)($body['tag'] ?? 'General')) ?: 'General',
        trim((string)($body['due_date'] ?? '')),
        $now,
        $now,
    ]);
    $id = (int)$pdo->lastInsertId();
    $task = $pdo->query("SELECT * FROM tasks WHERE id = {$id}")->fetch();
    json_out(201, ['task' => $task]);
}

if (preg_match('#^/api/tasks/(\d+)$#', $uri, $m)) {
    $u = require_user($pdo);
    $tid = (int)$m[1];
    if ($method === 'DELETE') {
        $stmt = $pdo->prepare('DELETE FROM tasks WHERE id = ? AND user_id = ?');
        $stmt->execute([$tid, (int)$u['id']]);
        json_out(200, ['message' => 'Task deleted']);
    }
    if ($method === 'PATCH') {
        $body = json_body();
        $fields = [];
        $vals = [];
        foreach (['title', 'description', 'status', 'priority', 'tag', 'due_date'] as $col) {
            if (array_key_exists($col, $body)) {
                $fields[] = "{$col} = ?";
                $vals[] = $body[$col];
            }
        }
        if ($fields) {
            $fields[] = 'updated_at = ?';
            $vals[] = now_iso();
            $vals[] = $tid;
            $vals[] = (int)$u['id'];
            $stmt = $pdo->prepare('UPDATE tasks SET ' . implode(', ', $fields) . ' WHERE id = ? AND user_id = ?');
            $stmt->execute($vals);
        }
        $stmt = $pdo->prepare('SELECT * FROM tasks WHERE id = ? AND user_id = ?');
        $stmt->execute([$tid, (int)$u['id']]);
        json_out(200, ['task' => $stmt->fetch()]);
    }
}

json_out(404, ['detail' => 'Route not found']);
