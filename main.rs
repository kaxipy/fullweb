// FlowDesk — Standalone Rust Backend (standard library only, zero Cargo crates)
//
// Compile & run:
//   rustc main.rs -O
//   ./main   (or main.exe on Windows)
// Serves index.html, style.css, javascpirt.js and core /api/* endpoints on http://127.0.0.1:8083

use std::collections::HashMap;
use std::fs;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::{Arc, Mutex};
use std::thread;

#[derive(Clone)]
struct Task {
    id: usize,
    title: String,
    description: String,
    status: String,
    priority: String,
    tag: String,
    due_date: String,
}

#[derive(Clone)]
struct Note {
    id: usize,
    title: String,
    content: String,
    tag: String,
    pinned: bool,
    color: String,
}

struct AppState {
    tasks: Vec<Task>,
    notes: Vec<Note>,
    next_task_id: usize,
    next_note_id: usize,
    theme: String,
    signed_in: bool,
}

impl AppState {
    fn seeded() -> Self {
        Self {
            tasks: vec![
                Task {
                    id: 1,
                    title: "Serve FlowDesk over Rust TcpListener".into(),
                    description: "Zero-crate multi-threaded HTTP/1.1 server using std::net.".into(),
                    status: "done".into(),
                    priority: "high".into(),
                    tag: "Rust".into(),
                    due_date: "".into(),
                },
                Task {
                    id: 2,
                    title: "Review memory-safe state locking".into(),
                    description: "Protect shared tasks and notes with Arc<Mutex<AppState>>.".into(),
                    status: "in_progress".into(),
                    priority: "medium".into(),
                    tag: "Backend".into(),
                    due_date: "".into(),
                },
                Task {
                    id: 3,
                    title: "Add persistent JSON snapshots".into(),
                    description: "Serialize tasks and markdown notes to disk.".into(),
                    status: "todo".into(),
                    priority: "low".into(),
                    tag: "Storage".into(),
                    due_date: "".into(),
                },
            ],
            notes: vec![Note {
                id: 1,
                title: "Rust Backend Notes".into(),
                content: "# FlowDesk on Rust\n\nCompiled directly with `rustc main.rs` using only `std`.".into(),
                tag: "Rust".into(),
                pinned: true,
                color: "amber".into(),
            }],
            next_task_id: 4,
            next_note_id: 2,
            theme: "dark".into(),
            signed_in: false,
        }
    }
}

fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn extract_json_field(body: &str, key: &str) -> Option<String> {
    let needle = format!("\"{}\"", key);
    let idx = body.find(&needle)?;
    let rest = &body[idx + needle.len()..];
    let colon = rest.find(':')?;
    let after = rest[colon + 1..].trim_start();
    if let Some(stripped) = after.strip_prefix('"') {
        let mut val = String::new();
        let mut escaped = false;
        for ch in stripped.chars() {
            if escaped {
                match ch {
                    'n' => val.push('\n'),
                    'r' => val.push('\r'),
                    't' => val.push('\t'),
                    c => val.push(c),
                }
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                return Some(val);
            } else {
                val.push(ch);
            }
        }
        None
    } else {
        let end = after.find([',', '}']).unwrap_or(after.len());
        Some(after[..end].trim().to_string())
    }
}

fn user_json(theme: &str) -> String {
    format!(
        "{{\"id\":1,\"name\":\"Alex Rivera\",\"email\":\"demo@flowdesk.dev\",\"role_title\":\"Rust Systems Engineer\",\"theme\":{},\"created_at\":\"2026-11-28T00:00:00Z\"}}",
        json_escape(theme)
    )
}

fn task_json(t: &Task) -> String {
    format!(
        "{{\"id\":{},\"title\":{},\"description\":{},\"status\":{},\"priority\":{},\"tag\":{},\"due_date\":{},\"position\":{},\"created_at\":\"2026-11-28T00:00:00Z\",\"updated_at\":\"2026-11-28T00:00:00Z\"}}",
        t.id,
        json_escape(&t.title),
        json_escape(&t.description),
        json_escape(&t.status),
        json_escape(&t.priority),
        json_escape(&t.tag),
        json_escape(&t.due_date),
        t.id
    )
}

fn note_json(n: &Note) -> String {
    format!(
        "{{\"id\":{},\"title\":{},\"content\":{},\"tag\":{},\"pinned\":{},\"color\":{},\"created_at\":\"2026-11-28T00:00:00Z\",\"updated_at\":\"2026-11-28T00:00:00Z\"}}",
        n.id,
        json_escape(&n.title),
        json_escape(&n.content),
        json_escape(&n.tag),
        n.pinned,
        json_escape(&n.color)
    )
}

fn write_response(mut stream: TcpStream, status: &str, content_type: &str, body: &[u8]) {
    let header = format!(
        "HTTP/1.1 {}\r\nContent-Type: {}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        status,
        content_type,
        body.len()
    );
    let _ = stream.write_all(header.as_bytes());
    let _ = stream.write_all(body);
    let _ = stream.flush();
}

fn handle_client(mut stream: TcpStream, state: Arc<Mutex<AppState>>) {
    let mut buf = [0u8; 16384];
    let n = match stream.read(&mut buf) {
        Ok(n) if n > 0 => n,
        _ => return,
    };
    let req = String::from_utf8_lossy(&buf[..n]);
    let mut parts = req.split("\r\n\r\n");
    let head = parts.next().unwrap_or("");
    let body = parts.next().unwrap_or("");

    let first_line = head.lines().next().unwrap_or("");
    let tokens: Vec<&str> = first_line.split_whitespace().collect();
    if tokens.len() < 2 {
        return;
    }
    let method = tokens[0];
    let path = tokens[1].split('?').next().unwrap_or("/");

    match (method, path) {
        ("GET", "/") => {
            let bytes = fs::read("index.html").unwrap_or_else(|_| b"<h1>index.html missing</h1>".to_vec());
            write_response(stream, "200 OK", "text/html; charset=utf-8", &bytes);
        }
        ("GET", "/style.css") => {
            let bytes = fs::read("style.css").unwrap_or_default();
            write_response(stream, "200 OK", "text/css; charset=utf-8", &bytes);
        }
        ("GET", "/javascpirt.js") => {
            let bytes = fs::read("javascpirt.js").unwrap_or_default();
            write_response(stream, "200 OK", "application/javascript; charset=utf-8", &bytes);
        }
        ("GET", "/api/health") => {
            write_response(
                stream,
                "200 OK",
                "application/json",
                br#"{"status":"ok","engine":"rust","database":"in-memory","timestamp":"2026-11-28T00:00:00Z"}"#,
            );
        }
        ("GET", "/api/auth/session") => {
            let st = state.lock().unwrap();
            let payload = if st.signed_in {
                format!("{{\"authenticated\":true,\"user\":{}}}", user_json(&st.theme))
            } else {
                "{\"authenticated\":false,\"user\":null}".to_string()
            };
            write_response(stream, "200 OK", "application/json", payload.as_bytes());
        }
        ("POST", "/api/auth/demo") | ("POST", "/api/auth/login") => {
            let mut st = state.lock().unwrap();
            st.signed_in = true;
            let payload = format!("{{\"user\":{}}}", user_json(&st.theme));
            write_response(stream, "200 OK", "application/json", payload.as_bytes());
        }
        ("POST", "/api/auth/logout") => {
            let mut st = state.lock().unwrap();
            st.signed_in = false;
            write_response(stream, "200 OK", "application/json", br#"{"message":"Signed out"}"#);
        }
        ("GET", "/api/dashboard") => {
            let st = state.lock().unwrap();
            let tasks_json: Vec<String> = st.tasks.iter().map(task_json).collect();
            let notes_json: Vec<String> = st.notes.iter().map(note_json).collect();
            let total = st.tasks.len();
            let done = st.tasks.iter().filter(|t| t.status == "done").count();
            let rate = if total == 0 { 0 } else { (done * 100) / total };
            let mut prio_counts: HashMap<&str, usize> = HashMap::from([("low", 0), ("medium", 0), ("high", 0), ("urgent", 0)]);
            for t in &st.tasks {
                if let Some(c) = prio_counts.get_mut(t.priority.as_str()) {
                    *c += 1;
                }
            }
            let payload = format!(
                "{{\"user\":{},\"tasks\":[{}],\"notes\":[{}],\"activity\":[],\"stats\":{{\"total_tasks\":{},\"completed_tasks\":{},\"active_tasks\":{},\"overdue_tasks\":0,\"total_notes\":{},\"pinned_notes\":1,\"completion_rate\":{},\"by_priority\":{{\"low\":{},\"medium\":{},\"high\":{},\"urgent\":{}}},\"weekly_activity\":[]}}}}",
                user_json(&st.theme),
                tasks_json.join(","),
                notes_json.join(","),
                total,
                done,
                total - done,
                st.notes.len(),
                rate,
                prio_counts["low"],
                prio_counts["medium"],
                prio_counts["high"],
                prio_counts["urgent"]
            );
            write_response(stream, "200 OK", "application/json", payload.as_bytes());
        }
        ("POST", "/api/tasks") => {
            let mut st = state.lock().unwrap();
            let title = extract_json_field(body, "title").unwrap_or_else(|| "Untitled".into());
            let task = Task {
                id: st.next_task_id,
                title,
                description: extract_json_field(body, "description").unwrap_or_default(),
                status: extract_json_field(body, "status").unwrap_or_else(|| "todo".into()),
                priority: extract_json_field(body, "priority").unwrap_or_else(|| "medium".into()),
                tag: extract_json_field(body, "tag").unwrap_or_else(|| "General".into()),
                due_date: extract_json_field(body, "due_date").unwrap_or_default(),
            };
            st.next_task_id += 1;
            let json = format!("{{\"task\":{}}}", task_json(&task));
            st.tasks.push(task);
            write_response(stream, "201 Created", "application/json", json.as_bytes());
        }
        _ if path.starts_with("/api/tasks/") => {
            let id: usize = path.trim_start_matches("/api/tasks/").parse().unwrap_or(0);
            let mut st = state.lock().unwrap();
            if method == "DELETE" {
                st.tasks.retain(|t| t.id != id);
                write_response(stream, "200 OK", "application/json", br#"{"message":"Task deleted"}"#);
            } else if let Some(t) = st.tasks.iter_mut().find(|t| t.id == id) {
                if let Some(v) = extract_json_field(body, "title") { t.title = v; }
                if let Some(v) = extract_json_field(body, "description") { t.description = v; }
                if let Some(v) = extract_json_field(body, "status") { t.status = v; }
                if let Some(v) = extract_json_field(body, "priority") { t.priority = v; }
                if let Some(v) = extract_json_field(body, "tag") { t.tag = v; }
                let json = format!("{{\"task\":{}}}", task_json(t));
                write_response(stream, "200 OK", "application/json", json.as_bytes());
            } else {
                write_response(stream, "404 Not Found", "application/json", br#"{"detail":"Task not found"}"#);
            }
        }
        _ => write_response(stream, "404 Not Found", "application/json", br#"{"detail":"Route not found"}"#),
    }
}

fn main() {
    let port = std::env::var("PORT").unwrap_or_else(|_| "8083".into());
    let addr = format!("127.0.0.1:{}", port);
    let listener = TcpListener::bind(&addr).expect("Failed to bind Rust HTTP port");
    println!("FlowDesk Rust backend running at http://{}", addr);

    let state = Arc::new(Mutex::new(AppState::seeded()));
    for stream in listener.incoming().flatten() {
        let shared = Arc::clone(&state);
        thread::spawn(move || handle_client(stream, shared));
    }
}
