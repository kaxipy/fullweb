# FlowDesk — Ruby Rack Backend (config.ru)
#
# Run with:
#   rackup -p 8086 config.ru

require 'json'
require 'securerandom'
require 'time'

class FlowDeskApp
  COOKIE_NAME = 'flowdesk_ruby_session'

  def initialize
    @sessions = {}
    @users = [
      {
        id: 1,
        name: 'Alex Rivera',
        email: 'demo@flowdesk.dev',
        role_title: 'Ruby Platform Engineer',
        theme: 'dark',
        created_at: Time.now.utc.iso8601
      }
    ]
    @tasks = [
      {
        id: 1, user_id: 1, title: 'Serve FlowDesk via Rack config.ru',
        description: 'Lightweight Ruby Rack middleware serving static files and REST JSON.',
        status: 'done', priority: 'high', tag: 'Ruby', due_date: '', position: 1,
        created_at: Time.now.utc.iso8601, updated_at: Time.now.utc.iso8601
      },
      {
        id: 2, user_id: 1, title: 'Sync Kanban updates',
        description: 'Handle PATCH /api/tasks/:id transitions cleanly.',
        status: 'in_progress', priority: 'medium', tag: 'API', due_date: '', position: 2,
        created_at: Time.now.utc.iso8601, updated_at: Time.now.utc.iso8601
      }
    ]
    @notes = [
      {
        id: 1, user_id: 1, title: 'Ruby Rack Backend Notes',
        content: "# FlowDesk on Ruby\n\nPowered by `config.ru` Rack interface.",
        tag: 'Ruby', pinned: true, color: 'rose',
        created_at: Time.now.utc.iso8601, updated_at: Time.now.utc.iso8601
      }
    ]
    @next_task_id = 3
  end

  def call(env)
    req = Rack::Request.new(env)
    path = req.path_info
    method = req.request_method

    case [method, path]
    when ['GET', '/']
      serve_file('index.html', 'text/html; charset=utf-8')
    when ['GET', '/style.css']
      serve_file('style.css', 'text/css; charset=utf-8')
    when ['GET', '/javascpirt.js']
      serve_file('javascpirt.js', 'application/javascript; charset=utf-8')
    when ['GET', '/api/health']
      json_res(200, { status: 'ok', engine: 'ruby-rack', database: 'in-memory', timestamp: Time.now.utc.iso8601 })
    when ['GET', '/api/auth/session']
      user = current_user(req)
      json_res(200, { authenticated: !user.nil?, user: user })
    when ['POST', '/api/auth/demo']
      user = @users.first
      token = SecureRandom.hex(24)
      @sessions[token] = user[:id]
      res = Rack::Response.new([{ user: user }.to_json], 200, { 'content-type' => 'application/json' })
      res.set_cookie(COOKIE_NAME, value: token, path: '/', httponly: true, same_site: :lax)
      res.finish
    when ['POST', '/api/auth/logout']
      res = Rack::Response.new([{ message: 'Signed out' }.to_json], 200, { 'content-type' => 'application/json' })
      res.delete_cookie(COOKIE_NAME, path: '/')
      res.finish
    when ['GET', '/api/dashboard']
      user = current_user(req)
      return json_res(401, { detail: 'Authentication required.' }) unless user

      tasks = @tasks.select { |t| t[:user_id] == user[:id] }
      notes = @notes.select { |n| n[:user_id] == user[:id] }
      done = tasks.count { |t| t[:status] == 'done' }
      total = tasks.length
      json_res(200, {
        user: user,
        tasks: tasks,
        notes: notes,
        activity: [],
        stats: {
          total_tasks: total,
          completed_tasks: done,
          active_tasks: total - done,
          overdue_tasks: 0,
          total_notes: notes.length,
          pinned_notes: notes.count { |n| n[:pinned] },
          completion_rate: total.zero? ? 0 : ((done * 100.0) / total).round,
          by_priority: {
            low: tasks.count { |t| t[:priority] == 'low' },
            medium: tasks.count { |t| t[:priority] == 'medium' },
            high: tasks.count { |t| t[:priority] == 'high' },
            urgent: tasks.count { |t| t[:priority] == 'urgent' }
          },
          weekly_activity: []
        }
      })
    when ['POST', '/api/tasks']
      user = current_user(req)
      return json_res(401, { detail: 'Authentication required.' }) unless user

      body = JSON.parse(req.body.read)
      task = {
        id: @next_task_id, user_id: user[:id],
        title: (body['title'] || 'Untitled').strip,
        description: body['description'] || '',
        status: body['status'] || 'todo',
        priority: body['priority'] || 'medium',
        tag: body['tag'] || 'General',
        due_date: body['due_date'] || '',
        position: @next_task_id,
        created_at: Time.now.utc.iso8601,
        updated_at: Time.now.utc.iso8601
      }
      @next_task_id += 1
      @tasks << task
      json_res(201, { task: task })
    else
      json_res(404, { detail: 'Route not found' })
    end
  end

  private

  def current_user(req)
    token = req.cookies[COOKIE_NAME]
    uid = @sessions[token]
    @users.find { |u| u[:id] == uid }
  end

  def serve_file(name, content_type)
    path = File.join(__dir__, name)
    return json_res(404, { detail: 'File not found' }) unless File.exist?(path)

    [200, { 'content-type' => content_type }, [File.read(path)]]
  end

  def json_res(code, payload)
    [code, { 'content-type' => 'application/json; charset=utf-8' }, [payload.to_json]]
  end
end

run FlowDeskApp.new
