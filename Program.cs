// FlowDesk — Standalone C# / .NET Backend (System.Net.HttpListener + System.Text.Json)
//
// Run inside a .NET console project (`dotnet run`) listening on http://127.0.0.1:8084/

using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace FlowDesk;

public sealed class Program
{
    private const string SessionCookie = "flowdesk_dotnet_session";
    private static readonly string BaseDir = Directory.GetCurrentDirectory();
    private static readonly JsonSerializerOptions JsonOpts = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };

    private static int _nextUserId = 1;
    private static int _nextTaskId = 1;
    private static int _nextNoteId = 1;

    private static readonly ConcurrentDictionary<int, UserRecord> Users = new();
    private static readonly ConcurrentDictionary<string, int> Sessions = new();
    private static readonly List<TaskRecord> Tasks = new();
    private static readonly List<NoteRecord> Notes = new();
    private static readonly object SyncLock = new();

    public static async Task Main(string[] args)
    {
        SeedDemoUser();
        var port = Environment.GetEnvironmentVariable("PORT") ?? "8084";
        var prefix = $"http://127.0.0.1:{port}/";

        using var listener = new HttpListener();
        listener.Prefixes.Add(prefix);
        listener.Start();
        Console.WriteLine($"FlowDesk C# (.NET) backend running at {prefix}");

        while (true)
        {
            var ctx = await listener.GetContextAsync();
            _ = Task.Run(() => HandleRequestAsync(ctx));
        }
    }

    private static async Task HandleRequestAsync(HttpListenerContext ctx)
    {
        var req = ctx.Request;
        var res = ctx.Response;
        var path = req.Url?.AbsolutePath ?? "/";
        var method = req.HttpMethod.ToUpperInvariant();

        try
        {
            if (method == "GET" && path == "/")
            {
                await SendFileAsync(res, Path.Combine(BaseDir, "index.html"), "text/html; charset=utf-8");
            }
            else if (method == "GET" && path == "/style.css")
            {
                await SendFileAsync(res, Path.Combine(BaseDir, "style.css"), "text/css; charset=utf-8");
            }
            else if (method == "GET" && path == "/javascpirt.js")
            {
                await SendFileAsync(res, Path.Combine(BaseDir, "javascpirt.js"), "application/javascript; charset=utf-8");
            }
            else if (method == "GET" && path == "/api/health")
            {
                await SendJsonAsync(res, 200, new { status = "ok", engine = "csharp-dotnet", database = "in-memory", timestamp = DateTime.UtcNow.ToString("O") });
            }
            else if (method == "GET" && path == "/api/auth/session")
            {
                var user = CurrentUser(req);
                await SendJsonAsync(res, 200, new { authenticated = user != null, user });
            }
            else if (method == "POST" && path == "/api/auth/demo")
            {
                var demo = Users.Values.First(u => u.Email == "demo@flowdesk.dev");
                SetSessionCookie(res, demo.Id);
                await SendJsonAsync(res, 200, new { user = demo });
            }
            else if (method == "POST" && path == "/api/auth/login")
            {
                var body = await ReadJsonAsync<Dictionary<string, string>>(req);
                var email = (body.GetValueOrDefault("email") ?? "").Trim().ToLowerInvariant();
                var pass = body.GetValueOrDefault("password") ?? "";
                var user = Users.Values.FirstOrDefault(u => u.Email == email && u.PasswordHash == Hash(pass));
                if (user is null)
                {
                    await SendJsonAsync(res, 401, new { detail = "Invalid email or password." });
                    return;
                }
                SetSessionCookie(res, user.Id);
                await SendJsonAsync(res, 200, new { user });
            }
            else if (method == "POST" && path == "/api/auth/logout")
            {
                res.AppendHeader("Set-Cookie", $"{SessionCookie}=; Path=/; Max-Age=0; HttpOnly");
                await SendJsonAsync(res, 200, new { message = "Signed out" });
            }
            else if (method == "GET" && path == "/api/dashboard")
            {
                var user = CurrentUser(req);
                if (user is null) { await SendJsonAsync(res, 401, new { detail = "Authentication required." }); return; }

                List<TaskRecord> userTasks;
                List<NoteRecord> userNotes;
                lock (SyncLock)
                {
                    userTasks = Tasks.Where(t => t.UserId == user.Id).ToList();
                    userNotes = Notes.Where(n => n.UserId == user.Id).ToList();
                }

                var total = userTasks.Count;
                var done = userTasks.Count(t => t.Status == "done");
                var rate = total == 0 ? 0 : (int)Math.Round(done * 100.0 / total);

                await SendJsonAsync(res, 200, new
                {
                    user,
                    tasks = userTasks,
                    notes = userNotes,
                    activity = Array.Empty<object>(),
                    stats = new
                    {
                        total_tasks = total,
                        completed_tasks = done,
                        active_tasks = total - done,
                        overdue_tasks = 0,
                        total_notes = userNotes.Count,
                        pinned_notes = userNotes.Count(n => n.Pinned),
                        completion_rate = rate,
                        by_priority = new
                        {
                            low = userTasks.Count(t => t.Priority == "low"),
                            medium = userTasks.Count(t => t.Priority == "medium"),
                            high = userTasks.Count(t => t.Priority == "high"),
                            urgent = userTasks.Count(t => t.Priority == "urgent"),
                        },
                        weekly_activity = Array.Empty<object>(),
                    }
                });
            }
            else if (path == "/api/tasks" && method == "POST")
            {
                var user = CurrentUser(req);
                if (user is null) { await SendJsonAsync(res, 401, new { detail = "Authentication required." }); return; }
                var body = await ReadJsonAsync<Dictionary<string, string>>(req);
                var task = new TaskRecord
                {
                    Id = Interlocked.Increment(ref _nextTaskId),
                    UserId = user.Id,
                    Title = (body.GetValueOrDefault("title") ?? "Untitled").Trim(),
                    Description = body.GetValueOrDefault("description") ?? "",
                    Status = body.GetValueOrDefault("status") ?? "todo",
                    Priority = body.GetValueOrDefault("priority") ?? "medium",
                    Tag = body.GetValueOrDefault("tag") ?? "General",
                    DueDate = body.GetValueOrDefault("due_date") ?? "",
                    CreatedAt = DateTime.UtcNow.ToString("O"),
                    UpdatedAt = DateTime.UtcNow.ToString("O"),
                };
                lock (SyncLock) { Tasks.Add(task); }
                await SendJsonAsync(res, 201, new { task });
            }
            else
            {
                await SendJsonAsync(res, 404, new { detail = "Route not found" });
            }
        }
        catch (Exception ex)
        {
            await SendJsonAsync(res, 500, new { detail = ex.Message });
        }
    }

    private static void SeedDemoUser()
    {
        var demo = new UserRecord
        {
            Id = Interlocked.Increment(ref _nextUserId),
            Name = "Alex Rivera",
            Email = "demo@flowdesk.dev",
            PasswordHash = Hash("demo1234"),
            RoleTitle = ".NET Systems Architect",
            Theme = "dark",
            CreatedAt = DateTime.UtcNow.ToString("O"),
        };
        Users[demo.Id] = demo;
        lock (SyncLock)
        {
            Tasks.Add(new TaskRecord { Id = Interlocked.Increment(ref _nextTaskId), UserId = demo.Id, Title = "Implement C# HttpListener API", Description = "Handle async HTTP requests with System.Text.Json.", Status = "done", Priority = "high", Tag = "C#", CreatedAt = DateTime.UtcNow.ToString("O"), UpdatedAt = DateTime.UtcNow.ToString("O") });
            Tasks.Add(new TaskRecord { Id = Interlocked.Increment(ref _nextTaskId), UserId = demo.Id, Title = "Verify .NET runtime integration", Description = "Test session cookies and dashboard metrics.", Status = "in_progress", Priority = "medium", Tag = ".NET", CreatedAt = DateTime.UtcNow.ToString("O"), UpdatedAt = DateTime.UtcNow.ToString("O") });
            Notes.Add(new NoteRecord { Id = Interlocked.Increment(ref _nextNoteId), UserId = demo.Id, Title = "C# Backend Notes", Content = "# FlowDesk on .NET\n\nServed via `System.Net.HttpListener`.", Tag = "C#", Pinned = true, Color = "indigo", CreatedAt = DateTime.UtcNow.ToString("O"), UpdatedAt = DateTime.UtcNow.ToString("O") });
        }
    }

    private static UserRecord? CurrentUser(HttpListenerRequest req)
    {
        var cookie = req.Cookies[SessionCookie]?.Value;
        return cookie != null && Sessions.TryGetValue(cookie, out var uid) && Users.TryGetValue(uid, out var u) ? u : null;
    }

    private static void SetSessionCookie(HttpListenerResponse res, int userId)
    {
        var token = Convert.ToBase64String(RandomNumberGenerator.GetBytes(24));
        Sessions[token] = userId;
        res.AppendHeader("Set-Cookie", $"{SessionCookie}={token}; Path=/; HttpOnly; SameSite=Lax");
    }

    private static string Hash(string raw) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(raw)));

    private static async Task<T> ReadJsonAsync<T>(HttpListenerRequest req) where T : new()
    {
        using var reader = new StreamReader(req.InputStream, Encoding.UTF8);
        var text = await reader.ReadToEndAsync();
        return JsonSerializer.Deserialize<T>(text) ?? new T();
    }

    private static async Task SendFileAsync(HttpListenerResponse res, string path, string contentType)
    {
        if (!File.Exists(path)) { await SendJsonAsync(res, 404, new { detail = "File missing" }); return; }
        var bytes = await File.ReadAllBytesAsync(path);
        res.StatusCode = 200;
        res.ContentType = contentType;
        await res.OutputStream.WriteAsync(bytes);
        res.Close();
    }

    private static async Task SendJsonAsync(HttpListenerResponse res, int status, object payload)
    {
        var bytes = Encoding.UTF8.GetBytes(JsonSerializer.Serialize(payload, JsonOpts));
        res.StatusCode = status;
        res.ContentType = "application/json; charset=utf-8";
        await res.OutputStream.WriteAsync(bytes);
        res.Close();
    }
}

public sealed class UserRecord
{
    public int Id { get; set; }
    public string Name { get; set; } = "";
    public string Email { get; set; } = "";
    public string PasswordHash { get; set; } = "";
    public string RoleTitle { get; set; } = "";
    public string Theme { get; set; } = "dark";
    public string CreatedAt { get; set; } = "";
}

public sealed class TaskRecord
{
    public int Id { get; set; }
    public int UserId { get; set; }
    public string Title { get; set; } = "";
    public string Description { get; set; } = "";
    public string Status { get; set; } = "todo";
    public string Priority { get; set; } = "medium";
    public string Tag { get; set; } = "General";
    public string DueDate { get; set; } = "";
    public int Position => Id;
    public string CreatedAt { get; set; } = "";
    public string UpdatedAt { get; set; } = "";
}

public sealed class NoteRecord
{
    public int Id { get; set; }
    public int UserId { get; set; }
    public string Title { get; set; } = "";
    public string Content { get; set; } = "";
    public string Tag { get; set; } = "Note";
    public bool Pinned { get; set; }
    public string Color { get; set; } = "slate";
    public string CreatedAt { get; set; } = "";
    public string UpdatedAt { get; set; } = "";
}
