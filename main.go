// FlowDesk — Standalone Go Backend (standard library only)
//
// Run with:
//   go run main.go
// Serves index.html, style.css, javascpirt.js and /api/* on http://127.0.0.1:8082
package main

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"
)

const sessionCookieName = "flowdesk_go_session"

type User struct {
	ID           int    `json:"id"`
	Name         string `json:"name"`
	Email        string `json:"email"`
	PasswordHash string `json:"-"`
	RoleTitle    string `json:"role_title"`
	Theme        string `json:"theme"`
	CreatedAt    string `json:"created_at"`
}

type Task struct {
	ID          int    `json:"id"`
	UserID      int    `json:"-"`
	Title       string `json:"title"`
	Description string `json:"description"`
	Status      string `json:"status"`
	Priority    string `json:"priority"`
	Tag         string `json:"tag"`
	DueDate     string `json:"due_date"`
	Position    int    `json:"position"`
	CreatedAt   string `json:"created_at"`
	UpdatedAt   string `json:"updated_at"`
}

type Note struct {
	ID        int    `json:"id"`
	UserID    int    `json:"-"`
	Title     string `json:"title"`
	Content   string `json:"content"`
	Tag       string `json:"tag"`
	Pinned    bool   `json:"pinned"`
	Color     string `json:"color"`
	CreatedAt string `json:"created_at"`
	UpdatedAt string `json:"updated_at"`
}

type Activity struct {
	ID          int    `json:"id"`
	UserID      int    `json:"-"`
	Action      string `json:"action"`
	EntityType  string `json:"entity_type"`
	EntityTitle string `json:"entity_title"`
	CreatedAt   string `json:"created_at"`
}

type Store struct {
	mu         sync.RWMutex
	users      map[int]*User
	sessions   map[string]int
	tasks      []*Task
	notes      []*Note
	activities []*Activity
	nextUserID int
	nextTaskID int
	nextNoteID int
	nextActID  int
}

var store = &Store{
	users:      make(map[int]*User),
	sessions:   make(map[string]int),
	nextUserID: 1,
	nextTaskID: 1,
	nextNoteID: 1,
	nextActID:  1,
}

func nowISO() string {
	return time.Now().UTC().Format(time.RFC3339)
}

func dateOffset(days int) string {
	return time.Now().UTC().AddDate(0, 0, days).Format("2006-01-02")
}

func hashPass(p string) string {
	sum := sha256.Sum256([]byte(p))
	return hex.EncodeToString(sum[:])
}

func newToken() string {
	b := make([]byte, 24)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func (s *Store) seedDemoLocked() *User {
	for _, u := range s.users {
		if u.Email == "demo@flowdesk.dev" {
			return u
		}
	}
	u := &User{
		ID:           s.nextUserID,
		Name:         "Alex Rivera",
		Email:        "demo@flowdesk.dev",
		PasswordHash: hashPass("demo1234"),
		RoleTitle:    "Lead Full-Stack Engineer",
		Theme:        "dark",
		CreatedAt:    nowISO(),
	}
	s.nextUserID++
	s.users[u.ID] = u
	s.seedWorkspaceLocked(u.ID)
	return u
}

func (s *Store) seedWorkspaceLocked(userID int) {
	now := nowISO()
	samples := []struct {
		title, desc, status, prio, tag, due string
	}{
		{"Build Go net/http REST router", "Serve static assets and JSON endpoints concurrently.", "done", "high", "Go", dateOffset(-1)},
		{"Add drag-and-drop Kanban sync", "Persist card moves across columns via PATCH /api/tasks/:id.", "in_progress", "medium", "Frontend", dateOffset(2)},
		{"Configure production TLS proxy", "Set Secure cookie flags and reverse proxy headers.", "todo", "urgent", "DevOps", dateOffset(4)},
	}
	for _, item := range samples {
		t := &Task{
			ID: s.nextTaskID, UserID: userID, Title: item.title, Description: item.desc,
			Status: item.status, Priority: item.prio, Tag: item.tag, DueDate: item.due,
			Position: s.nextTaskID, CreatedAt: now, UpdatedAt: now,
		}
		s.nextTaskID++
		s.tasks = append(s.tasks, t)
	}
	s.notes = append(s.notes, &Note{
		ID: s.nextNoteID, UserID: userID, Title: "Go Backend Notes",
		Content: "# FlowDesk on Go\n\nRunning on `net/http` with `sync.RWMutex` concurrency safety.",
		Tag: "Go", Pinned: true, Color: "emerald", CreatedAt: now, UpdatedAt: now,
	})
	s.nextNoteID++
	s.logActivityLocked(userID, "Initialized", "workspace", "Go Backend")
}

func (s *Store) logActivityLocked(userID int, action, entityType, title string) {
	s.activities = append(s.activities, &Activity{
		ID: s.nextActID, UserID: userID, Action: action,
		EntityType: entityType, EntityTitle: title, CreatedAt: nowISO(),
	})
	s.nextActID++
}

func currentUser(r *http.Request) *User {
	c, err := r.Cookie(sessionCookieName)
	if err != nil {
		return nil
	}
	store.mu.RLock()
	defer store.mu.RUnlock()
	uid, ok := store.sessions[c.Value]
	if !ok {
		return nil
	}
	return store.users[uid]
}

func setSessionCookie(w http.ResponseWriter, userID int) {
	tok := newToken()
	store.mu.Lock()
	store.sessions[tok] = userID
	store.mu.Unlock()
	http.SetCookie(w, &http.Cookie{
		Name:     sessionCookieName,
		Value:    tok,
		Path:     "/",
		MaxAge:   60 * 60 * 24 * 7,
		HttpOnly: true,
		SameSite: http.SameSiteLaxMode,
	})
}

func main() {
	store.mu.Lock()
	store.seedDemoLocked()
	store.mu.Unlock()

	mux := http.NewServeMux()
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/":
			http.ServeFile(w, r, "index.html")
		case "/style.css":
			http.ServeFile(w, r, "style.css")
		case "/javascpirt.js":
			http.ServeFile(w, r, "javascpirt.js")
		default:
			writeJSON(w, http.StatusNotFound, map[string]string{"detail": "Not found"})
		}
	})

	mux.HandleFunc("/api/health", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{
			"status": "ok", "engine": "go", "database": "in-memory", "timestamp": nowISO(),
		})
	})

	mux.HandleFunc("/api/auth/session", func(w http.ResponseWriter, r *http.Request) {
		u := currentUser(r)
		writeJSON(w, http.StatusOK, map[string]any{"authenticated": u != nil, "user": u})
	})

	mux.HandleFunc("/api/auth/demo", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"detail": "Method not allowed"})
			return
		}
		store.mu.Lock()
		demo := store.seedDemoLocked()
		store.mu.Unlock()
		setSessionCookie(w, demo.ID)
		writeJSON(w, http.StatusOK, map[string]any{"user": demo})
	})

	mux.HandleFunc("/api/auth/login", func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			Email    string `json:"email"`
			Password string `json:"password"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"detail": "Invalid JSON"})
			return
		}
		email := strings.ToLower(strings.TrimSpace(body.Email))
		store.mu.RLock()
		var found *User
		for _, u := range store.users {
			if u.Email == email && u.PasswordHash == hashPass(body.Password) {
				found = u
				break
			}
		}
		store.mu.RUnlock()
		if found == nil {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Invalid email or password."})
			return
		}
		setSessionCookie(w, found.ID)
		writeJSON(w, http.StatusOK, map[string]any{"user": found})
	})

	mux.HandleFunc("/api/auth/register", func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			Name      string `json:"name"`
			Email     string `json:"email"`
			Password  string `json:"password"`
			RoleTitle string `json:"role_title"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"detail": "Invalid JSON"})
			return
		}
		email := strings.ToLower(strings.TrimSpace(body.Email))
		if len(strings.TrimSpace(body.Name)) < 2 || !strings.Contains(email, "@") || len(body.Password) < 6 {
			writeJSON(w, http.StatusUnprocessableEntity, map[string]string{"detail": "Provide valid name, email, and password."})
			return
		}
		store.mu.Lock()
		for _, u := range store.users {
			if u.Email == email {
				store.mu.Unlock()
				writeJSON(w, http.StatusConflict, map[string]string{"detail": "Email already registered."})
				return
			}
		}
		role := strings.TrimSpace(body.RoleTitle)
		if role == "" {
			role = "Product Builder"
		}
		u := &User{
			ID: store.nextUserID, Name: strings.TrimSpace(body.Name), Email: email,
			PasswordHash: hashPass(body.Password), RoleTitle: role, Theme: "dark", CreatedAt: nowISO(),
		}
		store.nextUserID++
		store.users[u.ID] = u
		store.seedWorkspaceLocked(u.ID)
		store.mu.Unlock()
		setSessionCookie(w, u.ID)
		writeJSON(w, http.StatusCreated, map[string]any{"user": u})
	})

	mux.HandleFunc("/api/auth/logout", func(w http.ResponseWriter, r *http.Request) {
		http.SetCookie(w, &http.Cookie{Name: sessionCookieName, Value: "", Path: "/", MaxAge: -1, HttpOnly: true})
		writeJSON(w, http.StatusOK, map[string]string{"message": "Signed out"})
	})

	mux.HandleFunc("/api/auth/preferences", func(w http.ResponseWriter, r *http.Request) {
		u := currentUser(r)
		if u == nil {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Authentication required."})
			return
		}
		var body struct {
			Name      *string `json:"name"`
			RoleTitle *string `json:"role_title"`
			Theme     *string `json:"theme"`
		}
		_ = json.NewDecoder(r.Body).Decode(&body)
		store.mu.Lock()
		if body.Name != nil && strings.TrimSpace(*body.Name) != "" {
			u.Name = strings.TrimSpace(*body.Name)
		}
		if body.RoleTitle != nil {
			u.RoleTitle = strings.TrimSpace(*body.RoleTitle)
		}
		if body.Theme != nil && (*body.Theme == "light" || *body.Theme == "dark") {
			u.Theme = *body.Theme
		}
		store.mu.Unlock()
		writeJSON(w, http.StatusOK, map[string]any{"user": u})
	})

	mux.HandleFunc("/api/dashboard", func(w http.ResponseWriter, r *http.Request) {
		u := currentUser(r)
		if u == nil {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Authentication required."})
			return
		}
		store.mu.RLock()
		defer store.mu.RUnlock()

		var userTasks []*Task
		var userNotes []*Note
		var userActs []*Activity
		byStatus := map[string]int{"todo": 0, "in_progress": 0, "review": 0, "done": 0}
		byPrio := map[string]int{"low": 0, "medium": 0, "high": 0, "urgent": 0}
		today := dateOffset(0)
		overdue := 0

		for _, t := range store.tasks {
			if t.UserID == u.ID {
				userTasks = append(userTasks, t)
				byStatus[t.Status]++
				byPrio[t.Priority]++
				if t.DueDate != "" && t.DueDate < today && t.Status != "done" {
					overdue++
				}
			}
		}
		pinned := 0
		for _, n := range store.notes {
			if n.UserID == u.ID {
				userNotes = append(userNotes, n)
				if n.Pinned {
					pinned++
				}
			}
		}
		for i := len(store.activities) - 1; i >= 0 && len(userActs) < 12; i-- {
			if store.activities[i].UserID == u.ID {
				userActs = append(userActs, store.activities[i])
			}
		}

		total := len(userTasks)
		done := byStatus["done"]
		rate := 0
		if total > 0 {
			rate = (done * 100) / total
		}
		weekly := make([]map[string]any, 0, 7)
		for offset := 6; offset >= 0; offset-- {
			d := dateOffset(-offset)
			lbl := time.Now().UTC().AddDate(0, 0, -offset).Format("Mon")
			cnt := 0
			for _, t := range userTasks {
				if strings.HasPrefix(t.UpdatedAt, d) {
					cnt++
				}
			}
			for _, n := range userNotes {
				if strings.HasPrefix(n.UpdatedAt, d) {
					cnt++
				}
			}
			weekly = append(weekly, map[string]any{"date": d, "label": lbl, "count": cnt})
		}

		writeJSON(w, http.StatusOK, map[string]any{
			"user": u, "tasks": userTasks, "notes": userNotes, "activity": userActs,
			"stats": map[string]any{
				"total_tasks": total, "completed_tasks": done, "active_tasks": total - done,
				"overdue_tasks": overdue, "total_notes": len(userNotes), "pinned_notes": pinned,
				"completion_rate": rate, "by_status": byStatus, "by_priority": byPrio, "weekly_activity": weekly,
			},
		})
	})

	mux.HandleFunc("/api/tasks", func(w http.ResponseWriter, r *http.Request) {
		u := currentUser(r)
		if u == nil {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Authentication required."})
			return
		}
		if r.Method == http.MethodGet {
			store.mu.RLock()
			var list []*Task
			for _, t := range store.tasks {
				if t.UserID == u.ID {
					list = append(list, t)
				}
			}
			store.mu.RUnlock()
			writeJSON(w, http.StatusOK, map[string]any{"tasks": list})
			return
		}
		if r.Method == http.MethodPost {
			var body Task
			if err := json.NewDecoder(r.Body).Decode(&body); err != nil || strings.TrimSpace(body.Title) == "" {
				writeJSON(w, http.StatusBadRequest, map[string]string{"detail": "Task title is required."})
				return
			}
			if body.Status == "" {
				body.Status = "todo"
			}
			if body.Priority == "" {
				body.Priority = "medium"
			}
			if body.Tag == "" {
				body.Tag = "General"
			}
			store.mu.Lock()
			body.ID = store.nextTaskID
			store.nextTaskID++
			body.UserID = u.ID
			body.Position = body.ID
			body.CreatedAt = nowISO()
			body.UpdatedAt = body.CreatedAt
			store.tasks = append(store.tasks, &body)
			store.logActivityLocked(u.ID, "Created", "task", body.Title)
			store.mu.Unlock()
			writeJSON(w, http.StatusCreated, map[string]any{"task": &body})
		}
	})

	mux.HandleFunc("/api/tasks/", func(w http.ResponseWriter, r *http.Request) {
		u := currentUser(r)
		if u == nil {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Authentication required."})
			return
		}
		id, err := strconv.Atoi(strings.TrimPrefix(r.URL.Path, "/api/tasks/"))
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"detail": "Invalid task ID"})
			return
		}
		store.mu.Lock()
		defer store.mu.Unlock()
		for idx, t := range store.tasks {
			if t.ID == id && t.UserID == u.ID {
				if r.Method == http.MethodDelete {
					store.tasks = append(store.tasks[:idx], store.tasks[idx+1:]...)
					store.logActivityLocked(u.ID, "Deleted", "task", t.Title)
					writeJSON(w, http.StatusOK, map[string]string{"message": "Task deleted"})
					return
				}
				if r.Method == http.MethodPatch {
					var patch map[string]any
					_ = json.NewDecoder(r.Body).Decode(&patch)
					if v, ok := patch["title"].(string); ok && strings.TrimSpace(v) != "" {
						t.Title = strings.TrimSpace(v)
					}
					if v, ok := patch["description"].(string); ok {
						t.Description = v
					}
					if v, ok := patch["status"].(string); ok {
						t.Status = v
					}
					if v, ok := patch["priority"].(string); ok {
						t.Priority = v
					}
					if v, ok := patch["tag"].(string); ok {
						t.Tag = v
					}
					if v, ok := patch["due_date"].(string); ok {
						t.DueDate = v
					}
					t.UpdatedAt = nowISO()
					store.logActivityLocked(u.ID, "Updated", "task", t.Title)
					writeJSON(w, http.StatusOK, map[string]any{"task": t})
					return
				}
			}
		}
		writeJSON(w, http.StatusNotFound, map[string]string{"detail": "Task not found."})
	})

	mux.HandleFunc("/api/notes", func(w http.ResponseWriter, r *http.Request) {
		u := currentUser(r)
		if u == nil {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Authentication required."})
			return
		}
		if r.Method == http.MethodGet {
			store.mu.RLock()
			var list []*Note
			for _, n := range store.notes {
				if n.UserID == u.ID {
					list = append(list, n)
				}
			}
			store.mu.RUnlock()
			writeJSON(w, http.StatusOK, map[string]any{"notes": list})
			return
		}
		if r.Method == http.MethodPost {
			var body Note
			if err := json.NewDecoder(r.Body).Decode(&body); err != nil || strings.TrimSpace(body.Title) == "" {
				writeJSON(w, http.StatusBadRequest, map[string]string{"detail": "Note title is required."})
				return
			}
			if body.Tag == "" {
				body.Tag = "Note"
			}
			if body.Color == "" {
				body.Color = "slate"
			}
			store.mu.Lock()
			body.ID = store.nextNoteID
			store.nextNoteID++
			body.UserID = u.ID
			body.CreatedAt = nowISO()
			body.UpdatedAt = body.CreatedAt
			store.notes = append(store.notes, &body)
			store.logActivityLocked(u.ID, "Created", "note", body.Title)
			store.mu.Unlock()
			writeJSON(w, http.StatusCreated, map[string]any{"note": &body})
		}
	})

	mux.HandleFunc("/api/notes/", func(w http.ResponseWriter, r *http.Request) {
		u := currentUser(r)
		if u == nil {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Authentication required."})
			return
		}
		id, err := strconv.Atoi(strings.TrimPrefix(r.URL.Path, "/api/notes/"))
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"detail": "Invalid note ID"})
			return
		}
		store.mu.Lock()
		defer store.mu.Unlock()
		for idx, n := range store.notes {
			if n.ID == id && n.UserID == u.ID {
				if r.Method == http.MethodDelete {
					store.notes = append(store.notes[:idx], store.notes[idx+1:]...)
					store.logActivityLocked(u.ID, "Deleted", "note", n.Title)
					writeJSON(w, http.StatusOK, map[string]string{"message": "Note deleted"})
					return
				}
				if r.Method == http.MethodPatch {
					var patch map[string]any
					_ = json.NewDecoder(r.Body).Decode(&patch)
					if v, ok := patch["title"].(string); ok && strings.TrimSpace(v) != "" {
						n.Title = strings.TrimSpace(v)
					}
					if v, ok := patch["content"].(string); ok {
						n.Content = v
					}
					if v, ok := patch["tag"].(string); ok {
						n.Tag = v
					}
					if v, ok := patch["color"].(string); ok {
						n.Color = v
					}
					if v, ok := patch["pinned"].(bool); ok {
						n.Pinned = v
					}
					n.UpdatedAt = nowISO()
					store.logActivityLocked(u.ID, "Updated", "note", n.Title)
					writeJSON(w, http.StatusOK, map[string]any{"note": n})
					return
				}
			}
		}
		writeJSON(w, http.StatusNotFound, map[string]string{"detail": "Note not found."})
	})

	port := os.Getenv("PORT")
	if port == "" {
		port = "8082"
	}
	addr := fmt.Sprintf("127.0.0.1:%s", port)
	log.Printf("FlowDesk Go backend running at http://%s\n", addr)
	log.Fatal(http.ListenAndServe(addr, mux))
}
