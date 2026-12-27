#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod native_stt;
mod native_voice;

use base64::Engine;
use serde_json::Value;
use std::{
    net::TcpListener,
    process::{Child, Command, Stdio},
    sync::Arc,
    time::{Duration, Instant},
};
use tauri::Manager;
use tokio::sync::Mutex;

struct Connection {
    target: String,
    remote_uid: u32,
    token: String,
    child: Option<Child>,
    port: u16,
    retry_after: Instant,
    tunnel_identity: Arc<()>,
}
impl Connection {
    fn stop(&mut self) {
        // start() always stops first, so even failed restarts invalidate snapshots.
        // A retained Arc prevents identity reuse while a music request is in flight.
        self.tunnel_identity = Arc::new(());
        if let Some(mut child) = self.child.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}
impl Drop for Connection {
    fn drop(&mut self) {
        self.stop();
    }
}
#[derive(Default)]
struct Backend(Mutex<Option<Connection>>);

fn validate(target: &str, token: &str) -> Result<(), String> {
    // Only an SSH alias/hostname or user@hostname. No options, spaces or shell syntax.
    let parts: Vec<_> = target.split('@').collect();
    if target.len() > 253
        || parts.len() > 2
        || parts.iter().any(|part| {
            part.is_empty()
                || !part.as_bytes()[0].is_ascii_alphanumeric()
                || !part
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
        })
    {
        return Err("Use an SSH alias, hostname, or user@hostname (no options).".into());
    }
    if token.is_empty() || token.len() > 1024 || !token.bytes().all(|c| c.is_ascii_graphic()) {
        return Err("Enter the desktop pairing code (UID:token, no spaces).".into());
    }
    Ok(())
}

// The UID comes from the server's private pairing output, never from a
// network response. Do not downgrade to a TCP destination for old clients.
fn pairing(code: &str) -> Result<(u32, String), String> {
    let error = "Paste the private desktop pairing code (UID:token) from --show-token.";
    let (id, token) = code.split_once(':').ok_or(error)?;
    let uid = id.parse::<u32>().map_err(|_| error)?;
    if uid == u32::MAX || uid.to_string() != id || token.len() != 43
        || !token.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_') {
        return Err(error.into());
    }
    Ok((uid, token.to_owned()))
}

fn begin_pairing(state: &mut Option<Connection>, target: &str, code: &str) -> Result<(u32, String), String> {
    // Drop the old credential and tunnel even if the new input is invalid.
    *state = None;
    validate(target, code)?;
    pairing(code)
}

fn forward_spec(port: u16, uid: u32) -> String {
    format!("127.0.0.1:{port}:/run/user/{uid}/harken-4317.sock")
}

fn start(connection: &mut Connection) -> Result<(), String> {
    connection.stop();
    // SSH cannot inherit a bound socket. ExitOnForwardFailure closes the small
    // release/bind race rather than silently connecting through an occupied port.
    let socket = TcpListener::bind("127.0.0.1:0").map_err(|_| "Cannot reserve a local port.")?;
    connection.port = socket
        .local_addr()
        .map_err(|_| "Cannot read local port.")?
        .port();
    drop(socket);
    #[cfg(windows)]
    let executable = {
        // Do not search the current directory or PATH for ssh.exe.
        let root = std::env::var_os("SystemRoot").ok_or("SystemRoot is unavailable.")?;
        std::path::PathBuf::from(root).join("System32/OpenSSH/ssh.exe")
    };
    #[cfg(not(windows))]
    let executable = std::path::PathBuf::from("/usr/bin/ssh");
    let mut command = Command::new(executable);
    command.args([
        "-N",
        "-T",
        "-a",
        "-x",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ConnectTimeout=8",
        "-o",
        "ConnectionAttempts=1",
        "-o",
        "ServerAliveInterval=10",
        "-o",
        "ServerAliveCountMax=2",
        "-o",
        "ControlMaster=no",
        "-o",
        "ControlPath=none",
        "-o",
        "PermitLocalCommand=no",
        "-o",
        "RemoteCommand=none",
        "-o",
        "ForwardAgent=no",
    ]);
    // Ignore SSH config to exclude configured commands and additional forwards.
    // Default known_hosts and default keys/ssh-agent are still used.
    command.args(["-F", "none", "-L"]);
    command.arg(forward_spec(connection.port, connection.remote_uid));
    command
        .arg(&connection.target)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    connection.child = Some(
        command
            .spawn()
            .map_err(|_| "Cannot start OpenSSH. Install Windows OpenSSH Client.")?,
    );
    Ok(())
}

fn valid_search_route(path: &str) -> bool {
    if path.len() > 8192 || path.chars().any(char::is_control) { return false; }
    let Some((endpoint, query)) = path.split_once('?') else { return false; };
    if !["/api/search", "/api/search/exchange"].contains(&endpoint) { return false; }
    let fields: Vec<_> = url::form_urlencoded::parse(query.as_bytes()).collect();
    let mut seen: std::collections::HashSet<String> = std::collections::HashSet::new();
    if fields.iter().any(|(key, _)| !seen.insert(key.to_string())) { return false; }
    if endpoint == "/api/search/exchange" {
        return fields.len() == 1 && fields[0].0 == "token" && !fields[0].1.is_empty()
            && fields[0].1.len() <= 4096 && fields[0].1.bytes().all(|c| c.is_ascii_alphanumeric() || b"._-=".contains(&c));
    }
    let Some((_, text)) = fields.iter().find(|(key, _)| key == "q") else { return false; };
    !text.trim().is_empty() && text.len() <= 256 && !text.chars().any(char::is_control)
        && fields.iter().all(|(key, value)| match key.as_ref() {
            "q" => true,
            "offset" => !value.is_empty() && value.bytes().all(|c| c.is_ascii_digit()) && value.parse::<u32>().map(|n| n <= 10000).unwrap_or(false),
            "limit" => !value.is_empty() && value.bytes().all(|c| c.is_ascii_digit()) && value.parse::<u32>().map(|n| (1..=50).contains(&n)).unwrap_or(false),
            _ => false,
        })
}
fn valid_project_files_route(path: &str) -> bool {
    if path.len() > 2067 || !path.is_ascii() || path.bytes().any(|c| c <= 32 || c == 127) {
        return false;
    }
    let Some(query) = path.strip_prefix("/api/project-files?") else { return false; };
    if query.len() > 2048 { return false; }
    let fields: Vec<_> = query.split('&').collect();
    if fields.len() != 2 { return false; }
    let mut thread = None;
    let mut relative = None;
    for field in fields {
        let Some((key, value)) = field.split_once('=') else { return false; };
        match key {
            "thread" if thread.is_none() => thread = Some(value),
            "path" if relative.is_none() => relative = Some(value),
            _ => return false,
        }
    }
    let Some(thread) = thread else { return false; };
    if thread.len() != 64 || !thread.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) {
        return false;
    }
    let Some(relative) = relative else { return false; };
    let raw = relative.as_bytes();
    let mut decoded = Vec::new();
    let mut index = 0;
    while index < raw.len() {
        let byte = match raw[index] {
            b'%' => {
                if index + 2 >= raw.len() { return false; }
                let hex = |c: u8| (c as char).to_digit(16).map(|n| n as u8);
                let (Some(a), Some(b)) = (hex(raw[index + 1]), hex(raw[index + 2])) else { return false; };
                index += 2;
                a * 16 + b
            }
            b'+' => b' ',
            c => c,
        };
        decoded.push(byte);
        index += 1;
    }
    if decoded.len() > 512 { return false; }
    if decoded.is_empty() { return true; }
    let components: Vec<_> = decoded.split(|c| *c == b'/').collect();
    components.len() <= 32 && components.iter().all(|part| {
        !part.is_empty() && part.len() <= 128
            && (part[0].is_ascii_alphanumeric() || part[0] == b'_')
            && !matches!(part.last(), Some(b' ' | b'.'))
            && part.iter().all(|c| c.is_ascii_alphanumeric() || b"_. ()+@,=-".contains(c))
    })
}
fn route(path: &str) -> Result<(), String> {
    if path.starts_with("/api/project-files") {
        return if valid_project_files_route(path) { Ok(()) }
            else { Err("Exact live thread and safe relative path required.".into()) };
    }
    if valid_search_route(path) { return Ok(()); }
    if let Some(thread) = path.strip_prefix("/api/input?thread=") {
        if thread.len() == 64 && thread.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) {
            return Ok(());
        }
        return Err("Exact input thread required".into());
    }
    if path == "/api/health" || path == "/api/threads" || path == "/api/dictation/providers" || path == "/api/music" {
        return Ok(());
    }
    if let Some(query) = path.strip_prefix("/api/code?") {
        let fields: Vec<_> = url::form_urlencoded::parse(query.as_bytes()).collect();
        if fields.len() == 2
            && fields.iter().filter(|(key, _)| key == "thread").count() == 1
            && fields.iter().filter(|(key, _)| key == "source").count() == 1
            && fields.iter().all(|(_, value)| value.len() == 64
                && value.bytes().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())) {
            return Ok(());
        }
        return Err("Exact live thread and supplied source identity required.".into());
    }
    if let Some(query) = path.strip_prefix("/api/project-prs?") {
        let fields: Vec<_> = url::form_urlencoded::parse(query.as_bytes()).collect();
        if fields.len() == 1 && fields[0].0 == "thread" && fields[0].1.len() == 64
            && fields[0].1.bytes().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()) {
            return Ok(());
        }
        return Err("Exact live thread required.".into());
    }
    if let Some(query) = path.strip_prefix("/api/messages?") {
        let fields: Vec<_> = url::form_urlencoded::parse(query.as_bytes()).collect();
        let thread = fields.iter().filter(|(key, _)| key == "thread").collect::<Vec<_>>();
        let revision = fields.iter().filter(|(key, _)| key == "revision").collect::<Vec<_>>();
        if thread.len() == 1 && !thread[0].1.is_empty() && thread[0].1.len() <= 512
            && !thread[0].1.chars().any(char::is_control)
            && revision.len() <= 1 && fields.len() == 1 + revision.len()
            && revision.iter().all(|(_, value)| value.len() == 64 && value.bytes().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())) {
            return Ok(());
        }
        return Err("Exact thread and optional revision required.".into());
    }
    if let Some(query) = path.strip_prefix("/api/submission?").or_else(|| path.strip_prefix("/api/reconciliation?")).or_else(|| path.strip_prefix("/api/models?")) {
        let fields: Vec<_> = url::form_urlencoded::parse(query.as_bytes()).collect();
        if fields.len() == 1
            && fields[0].0 == "thread"
            && !fields[0].1.is_empty()
            && fields[0].1.len() <= 512
            && !fields[0].1.chars().any(char::is_control)
        {
            return Ok(());
        }
    }
    Err("Unsupported GET route.".into())
}
fn read_http_error(code: u16, path: &str, body: Option<&[u8]>) -> String {
    let project_policy_denial = code == 403 && valid_project_files_route(path)
        && body.filter(|bytes| bytes.len() <= 1024)
            .and_then(|bytes| serde_json::from_slice::<Value>(bytes).ok())
            .and_then(|value| value.as_object().map(|object| object.len() == 1
                && object.get("error").and_then(Value::as_str) == Some("Project path blocked by safety policy")))
            .unwrap_or(false);
    match code {
        401 => "Harken server rejected the token.".into(),
        403 if !project_policy_denial => "Harken server refused the HTTP Host/origin (403). Use an updated desktop client; verify the server uses the default socket and forward port.".into(),
        code => format!("Harken server returned HTTP {} while requesting {}.", code, path.split('?').next().unwrap_or(path)),
    }
}
async fn request(connection: &Connection, path: &str) -> Result<Value, String> {
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(8))
        .build()
        .map_err(|_| "Cannot create HTTP client.")?;
    let mut response = client
        .get(format!("http://127.0.0.1:{}{}", connection.port, path))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token)
        .send()
        .await
        .map_err(|_| "Harken server unavailable.")?;
    if !response.status().is_success() {
        let code = response.status().as_u16();
        let mut body = Vec::new();
        // A policy-blocked project path is optional, but Host/origin rejection
        // remains a connection error. Read only a bounded body for this exact
        // validated route; never classify arbitrary 403 responses as optional.
        if code == 403 && valid_project_files_route(path) {
            loop {
                match response.chunk().await {
                    Ok(Some(chunk)) if body.len() + chunk.len() <= 1024 => body.extend_from_slice(&chunk),
                    Ok(None) => break,
                    _ => {
                        body.clear();
                        break;
                    }
                }
            }
        }
        return Err(read_http_error(code, path, Some(&body)));
    }
    response
        .json()
        .await
        .map_err(|_| "Invalid Harken server response.".into())
}
fn validated_external_url(value: &str) -> Result<String, String> {
    if value.len() > 8192 || value.chars().any(char::is_control) {
        return Err("Invalid external link.".into());
    }
    let parsed = url::Url::parse(value).map_err(|_| "Invalid external link.")?;
    if !["http", "https"].contains(&parsed.scheme()) || parsed.host_str().is_none()
        || !parsed.username().is_empty() || parsed.password().is_some() {
        return Err("Only HTTP/HTTPS links without embedded credentials can be opened.".into());
    }
    Ok(parsed.to_string())
}
#[tauri::command]
fn open_external(url: String) -> Result<(), String> {
    let target = validated_external_url(&url)?;
    open::that_detached(target).map_err(|_| "Cannot open the default browser.".into())
}
const PROTOCOL_VERSION: u64 = 1;
#[tauri::command]
fn app_info() -> Value {
    serde_json::json!({"version": env!("CARGO_PKG_VERSION"), "protocol_version": PROTOCOL_VERSION})
}
fn validate_health(value: &Value) -> Result<(), String> {
    let version = value["server_version"].as_str().unwrap_or("unknown (legacy server)");
    let protocol = value["protocol_version"].as_u64();
    let compatible = semver::Version::parse(version).ok().zip(semver::Version::parse(env!("CARGO_PKG_VERSION")).ok())
        .map(|(server, desktop)| server.major == desktop.major && server.minor == desktop.minor)
        .unwrap_or(false);
    if !compatible || protocol != Some(PROTOCOL_VERSION) {
        return Err(format!("Harken PREVIEW version mismatch: Desktop {} / protocol {}; server {} / protocol {}. Install matching major.minor client/server previews with protocol 1.", env!("CARGO_PKG_VERSION"), PROTOCOL_VERSION, version, protocol.map(|p| p.to_string()).unwrap_or_else(|| "unknown (legacy server)".into())));
    }
    Ok(())
}
async fn ready(connection: &mut Connection) -> Result<(), String> {
    match tokio::time::timeout(Duration::from_secs(15), wait_ready(connection)).await {
        Ok(result) => result,
        Err(_) => {
            connection.stop();
            Err("SSH/Harken server health check timed out.".into())
        }
    }
}
async fn wait_ready(connection: &mut Connection) -> Result<(), String> {
    start(connection)?;
    for _ in 0..24 {
        if connection
            .child
            .as_mut()
            .ok_or("SSH stopped.")?
            .try_wait()
            .map_err(|_| "Cannot check SSH.")?
            .is_some()
        {
            connection.stop();
            return Err("SSH exited. Verify hostname, key authentication and existing known_hosts using Windows OpenSSH first.".into());
        }
        match request(connection, "/api/health").await {
            Ok(value) if value["status"] == "ok" => {
                if let Err(error) = validate_health(&value) {
                    connection.stop();
                    return Err(error);
                }
                if value["mode"] != "coordinated" {
                    connection.stop();
                    return Err("Harken server does not provide coordinated control. Install matching client/server previews.".into());
                }
                return Ok(());
            }
            Err(error) if error == "Harken server rejected the token." => {
                connection.stop();
                return Err(error);
            }
            Err(error) if error.starts_with("Harken server refused") || error.starts_with("Harken server returned HTTP") => {
                connection.stop();
                return Err(error);
            }
            _ => {}
        }
        tokio::time::sleep(Duration::from_millis(250)).await;
    }
    connection.stop();
    Err("Harken server health check failed. Check the desktop pairing code, private server socket and OpenSSH stream-local forwarding support.".into())
}
#[tauri::command]
async fn connect(
    target: String,
    token: String,
    state: tauri::State<'_, Backend>,
) -> Result<(), String> {
    let mut state = state.0.lock().await;
    let (remote_uid, token) = begin_pairing(&mut state, &target, &token)?;
    let mut connection = Connection {
        target,
        remote_uid,
        token,
        child: None,
        port: 0,
        retry_after: Instant::now(),
        tunnel_identity: Arc::new(()),
    };
    ready(&mut connection).await?;
    *state = Some(connection);
    Ok(())
}
#[tauri::command]
async fn disconnect(state: tauri::State<'_, Backend>) -> Result<(), String> {
    *state.0.lock().await = None;
    Ok(())
}
fn optional_read_error(path: &str, error: &str) -> bool {
    (path.starts_with("/api/search?") || path.starts_with("/api/search/exchange?") || path.starts_with("/api/project-prs?") || path.starts_with("/api/code?") || path.starts_with("/api/project-files?") || path == "/api/music")
        && error.starts_with("Harken server returned HTTP ")
}
#[tauri::command]
async fn get_json(path: String, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    route(&path)?;
    let mut state = state.0.lock().await;
    let connection = state
        .as_mut()
        .ok_or("Connect to an existing Harken server first.")?;
    if connection.child.is_none() {
        if Instant::now() < connection.retry_after {
            return Err("Disconnected. Waiting to retry.".into());
        }
        if let Err(error) = ready(connection).await {
            connection.retry_after = Instant::now() + Duration::from_secs(10);
            if error == "Harken server rejected the token." || error.starts_with("SSH exited.") {
                *state = None;
            }
            return Err(error);
        }
    }
    match request(connection, &path).await {
        Ok(value) => Ok(value),
        Err(error) => {
            // Optional search/project/music views can fail while core session reads
            // remain healthy. Application HTTP errors do not reset the tunnel.
            if optional_read_error(&path, &error) { return Err(error); }
            connection.stop();
            connection.retry_after = Instant::now() + Duration::from_secs(10);
            if error == "Harken server rejected the token." || error.starts_with("SSH exited.") {
                *state = None;
            }
            Err(error)
        }
    }
}
fn valid_rename(text: &str) -> bool {
    text.strip_prefix("/rename ").map(|name| !name.is_empty() && name == name.trim() && name.len() <= 120 && !name.chars().any(char::is_control)).unwrap_or(false)
}
fn valid_personal_skill_name(name: &str) -> bool {
    let Some(command) = name.strip_prefix('/') else { return false; };
    if name.len() > 81 || !command.split(':').all(|segment| {
        !segment.is_empty() && segment.as_bytes()[0].is_ascii_alphanumeric()
            && segment.bytes().all(|c| c.is_ascii_alphanumeric() || b"_-".contains(&c))
    }) {
        return false;
    }
    // Built-in tokens never become personal skills, even with different case.
    // Namespaced commands are distinct exact names (for example /plugin:review).
    ![
        "clear", "compact", "cost", "context", "rename", "model", "exit", "quit", "help",
        "status", "config", "settings", "permissions", "permission", "allowed-tools",
        "add-dir", "agents", "mcp", "plugin", "plugins", "hooks", "init", "login", "logout",
        "ide", "terminal-setup", "vim", "sandbox", "resume", "fork", "rewind", "reset",
        "restore", "teleport", "remote-control", "remote-env", "export", "feedback", "bug",
        "doctor", "release-notes", "theme", "output-style", "memory", "plan", "fast", "voice",
        "tasks", "todos", "usage", "upgrade", "install-github-app", "install-slack-app",
        "keybindings", "keybindings-help", "desktop", "mobile",
    ].iter().any(|builtin| command.eq_ignore_ascii_case(builtin))
}
fn personal_skill_command(text: &str) -> Option<&str> {
    if text != text.trim() || text.chars().any(|c| c.is_control() || c == '\u{2028}' || c == '\u{2029}') {
        return None;
    }
    let command = match text.split_once(' ') {
        Some((command, arguments)) if !arguments.is_empty() && !arguments.starts_with(char::is_whitespace) => command,
        Some(_) => return None,
        None => text,
    };
    if valid_personal_skill_name(command) { Some(command) } else { None }
}
fn allowed_personal_skill(text: &str, policy: &Value) -> bool {
    let Some(command) = personal_skill_command(text) else { return false; };
    let Some(entries) = policy.get("allowed_skills").and_then(Value::as_array) else { return false; };
    // Validate the whole policy, not just the matching entry. Missing, oversized,
    // mixed-type, reserved or malformed policy entries all fail closed.
    entries.len() <= 64
        && entries.iter().all(|entry| entry.as_str().map(valid_personal_skill_name).unwrap_or(false))
        && entries.iter().any(|entry| entry.as_str() == Some(command))
}
fn valid_pr_action_fields(payload: &Value) -> bool {
    for (key, length) in [("generation", 32), ("snapshot_id", 64)] {
        let Some(id) = payload[key].as_str() else { return false; };
        if id.len() != length || !id.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) {
            return false;
        }
    }
    // as_u64 rejects floats and booleans, including integral-looking 1.0.
    payload["version"].as_u64().map(|version| (1..=9_007_199_254_740_991).contains(&version)).unwrap_or(false)
        && payload["number"].as_u64().map(|number| (1..=9_999_999_999).contains(&number)).unwrap_or(false)
        && matches!(payload["action"].as_str(), Some("review" | "rereview" | "approve" | "post" | "show-comments" | "address-comments" | "commit-push" | "request-rereview" | "resolve-comments" | "resolve-conflicts" | "merge"))
}
fn valid_prompt_pr_action(pr_action: Option<&Value>, has_attachments: bool) -> bool {
    let Some(payload) = pr_action else { return true; };
    let Some(object) = payload.as_object() else { return false; };
    let fields = ["generation", "version", "snapshot_id", "number", "action"];
    !has_attachments && object.len() == fields.len()
        && object.keys().all(|key| fields.contains(&key.as_str()))
        && valid_pr_action_fields(payload)
}
#[tauri::command]
async fn send_prompt(thread: String, request_id: String, text: String, attachment_ids: Option<Vec<String>>, pr_action: Option<Value>, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    let custom_command = text.trim_start().starts_with('/')
        && !["/cost", "/context", "/clear", "/compact"].contains(&text.as_str())
        && !valid_rename(&text);
    if thread.len() != 64 || !thread.bytes().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
        || request_id.len() != 36 || !request_id.bytes().enumerate().all(|(i,c)| if [8,13,18,23].contains(&i) { c == b'-' } else { c.is_ascii_hexdigit() && !c.is_ascii_uppercase() })
        || text.trim().is_empty() || text.len() > 32768 || text.trim_start().starts_with('<') || (custom_command && personal_skill_command(&text).is_none())
        || text.chars().any(|c| c.is_control() && c != '\n' && c != '\t') {
        return Err("Invalid bounded plain-text submission.".into());
    }
    if !valid_prompt_pr_action(pr_action.as_ref(), attachment_ids.is_some()) {
        return Err("Invalid project PR action metadata or attachment combination. Nothing sent.".into());
    }
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first. Nothing sent.")?;
    if connection.child.is_none() { return Err("Disconnected. Nothing sent; reconnect explicitly.".into()); }
    if custom_command {
        // Fetch current authenticated server policy under the same connection
        // lock. Never trust an IPC/UI allowlist, cache a grant or replay a POST.
        let policy = request(connection, "/api/threads").await?;
        if !allowed_personal_skill(&text, &policy) {
            return Err("Personal skill is not allowed by current server policy. Nothing sent.".into());
        }
    }
    // Fixed endpoint, one attempt, never restart/reconnect-and-send.
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .retry(reqwest::retry::never()).timeout(Duration::from_secs(20)).build().map_err(|_| "Cannot create HTTP client.")?;
    let mut payload = serde_json::json!({"thread":thread,"request_id":request_id,"text":text});
    // Metadata only: never rewrite the prompt or grant operations from its action.
    if let Some(action) = pr_action {
        payload["pr_action"] = action;
    }
    if let Some(ids) = attachment_ids {
        if ids.len() != 1 || ids[0].len() != 36 || text.trim_start().starts_with('/') { return Err("Invalid screenshot references".into()); }
        payload["attachment_ids"] = serde_json::json!(ids);
    }
    let response = client.post(format!("http://127.0.0.1:{}/api/send", connection.port))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token)
        .json(&payload)
        .send().await.map_err(|_| "Delivery unknown. Inspect submission status; do not resend.")?;
    if !response.status().is_success() { return Err("Submission not confirmed. Inspect status; do not resend.".into()); }
    response.json().await.map_err(|_| "Delivery unknown. Inspect status; do not resend.".into())
}
fn valid_thread_order(payload: &Value) -> bool {
    let Some(object) = payload.as_object() else { return false; };
    if object.len() != 2 || !object.contains_key("thread_ids") || !object.contains_key("revision") { return false; }
    let Some(revision) = payload["revision"].as_str() else { return false; };
    let Some(ids) = payload["thread_ids"].as_array() else { return false; };
    let mut unique = std::collections::HashSet::new();
    revision.len() == 32 && revision.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
        && ids.len() <= 1024 && ids.iter().all(|value| value.as_str().map(|id| id.len() == 64
            && id.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) && unique.insert(id)).unwrap_or(false))
}
fn thread_order_error(status: u16, body: Option<&Value>) -> Value {
    if status == 503 && body.and_then(|value| value.get("code")).and_then(Value::as_str) == Some("discovery_incomplete") {
        // Pass the bounded reason to the UI, never arbitrary server text.
        serde_json::json!({"code":"discovery_incomplete"})
    } else {
        "Thread order changed or save was not confirmed. Refresh before trying again.".into()
    }
}
#[tauri::command]
async fn reorder_threads(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, Value> {
    if !valid_thread_order(&payload) { return Err("Invalid thread order. Nothing saved.".into()); }
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first. Nothing saved.")?;
    if connection.child.is_none() { return Err("Disconnected. Nothing saved; reconnect explicitly.".into()); }
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(10)).build().map_err(|_| "Cannot create HTTP client.")?;
    let mut response = client.post(format!("http://127.0.0.1:{}/api/thread-order", connection.port))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token).json(&payload)
        .send().await.map_err(|_| "Thread order save unconfirmed. Refresh before trying again; nothing retried.")?;
    if !response.status().is_success() {
        let status = response.status().as_u16();
        // Recognize one bounded machine code, never surface arbitrary server text.
        let mut body = Vec::new();
        loop {
            match response.chunk().await {
                Ok(Some(chunk)) if body.len() + chunk.len() <= 4096 => body.extend_from_slice(&chunk),
                Ok(None) => break,
                _ => { body.clear(); break; }
            }
        }
        let value = serde_json::from_slice::<Value>(&body).ok();
        return Err(thread_order_error(status, value.as_ref()));
    }
    response.json().await.map_err(|_| "Thread order response unavailable. Refresh; nothing retried.".into())
}
fn valid_project_prs_seen(payload: &Value) -> bool {
    let Some(object) = payload.as_object() else { return false; };
    let fields = ["thread", "generation", "version", "snapshot_id", "number", "action", "request_id"];
    if object.len() != fields.len() || object.keys().any(|key| !fields.contains(&key.as_str())) { return false; }
    let Some(thread) = payload["thread"].as_str() else { return false; };
    let Some(request_id) = payload["request_id"].as_str() else { return false; };
    valid_interrupt_identifiers(thread, request_id) && valid_pr_action_fields(payload)
}
#[tauri::command]
async fn project_prs_seen(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    if !valid_project_prs_seen(&payload) { return Err("Invalid project PR action acknowledgment. Nothing saved.".into()); }
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first. Nothing saved.")?;
    if connection.child.is_none() { return Err("Disconnected. Nothing saved; reconnect explicitly.".into()); }
    // Acknowledgment metadata only: keep the connection lock through one fixed POST.
    // No prompts, retries, reconnects or tunnel changes on any failure.
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .retry(reqwest::retry::never()).timeout(Duration::from_secs(10)).build().map_err(|_| "Cannot create HTTP client.")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/project-prs/action", connection.port))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token).json(&payload)
        .send().await.map_err(|_| "Project PR action acknowledgment unconfirmed. Refresh; nothing retried.")?;
    if !response.status().is_success() { return Err("Project PR action acknowledgment was not saved or confirmed. Refresh; nothing retried.".into()); }
    response.json().await.map_err(|_| "Project PR action acknowledgment response unavailable. Refresh; nothing retried.".into())
}
fn valid_thread_activity(payload: &Value) -> bool {
    let Some(object) = payload.as_object() else { return false; };
    let fields = ["thread", "response_token", "visited"];
    if object.len() != fields.len() || object.keys().any(|key| !fields.contains(&key.as_str())) { return false; }
    let Some(thread) = payload["thread"].as_str() else { return false; };
    let Some(visited) = payload["visited"].as_bool() else { return false; };
    let valid_id = |id: &str| id.len() == 64
        && id.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c));
    let response_token = &payload["response_token"];
    valid_id(thread)
        && (response_token.is_null() || response_token.as_str().map(valid_id).unwrap_or(false))
        && (visited || !response_token.is_null())
}
#[tauri::command]
async fn thread_activity(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    if !valid_thread_activity(&payload) { return Err("Invalid thread activity. Nothing saved.".into()); }
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first. Nothing saved.")?;
    if connection.child.is_none() { return Err("Disconnected. Nothing saved; reconnect explicitly.".into()); }
    // Display metadata only: one fixed POST, never a prompt, retry or reconnect.
    // Failures leave the existing tunnel and prompt delivery state unchanged.
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .retry(reqwest::retry::never()).timeout(Duration::from_secs(10)).build().map_err(|_| "Cannot create HTTP client.")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/thread-activity", connection.port))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token).json(&payload)
        .send().await.map_err(|_| "Thread activity save unconfirmed. Refresh; nothing retried.")?;
    if !response.status().is_success() { return Err("Thread activity was not saved or confirmed. Refresh; nothing retried.".into()); }
    response.json().await.map_err(|_| "Thread activity response unavailable. Refresh; nothing retried.".into())
}
fn valid_thread_name(payload: &Value) -> bool {
    let Some(object) = payload.as_object() else { return false; };
    let fields = ["thread", "mode", "title", "revision"];
    if object.len() != fields.len() || object.keys().any(|key| !fields.contains(&key.as_str())) { return false; }
    for (key, length) in [("thread", 64), ("revision", 32)] {
        let Some(id) = payload[key].as_str() else { return false; };
        if id.len() != length || !id.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) {
            return false;
        }
    }
    let valid_title = match payload["mode"].as_str() {
        Some("auto") => payload["title"].is_null(),
        Some("pinned") => payload["title"].as_str().map(|title| {
            !title.is_empty() && title == title.trim() && title.len() <= 120
                // Conservative local guard for controls and common hidden format
                // characters. The server remains authoritative for Unicode policy.
                && !title.chars().any(|c| c.is_control() || matches!(c,
                    '\u{00ad}' | '\u{061c}' | '\u{180e}' | '\u{200b}'..='\u{200f}'
                    | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{206f}' | '\u{feff}'
                    | '\u{fff9}'..='\u{fffb}' | '\u{e0000}'..='\u{e007f}'))
        }).unwrap_or(false),
        _ => false,
    };
    valid_title && serde_json::to_vec(payload).map(|body| body.len() <= 1024).unwrap_or(false)
}
#[tauri::command]
async fn thread_name(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    if !valid_thread_name(&payload) { return Err("Invalid thread name metadata. Nothing saved.".into()); }
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first. Nothing saved.")?;
    if connection.child.is_none() { return Err("Disconnected. Nothing saved; reconnect explicitly.".into()); }
    // Metadata only: hold the same lock as thread_activity through one fixed POST.
    // Never rename an agent session, retry, reconnect or change the tunnel here.
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .retry(reqwest::retry::never()).timeout(Duration::from_secs(10)).build().map_err(|_| "Cannot create HTTP client.")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/thread-name", connection.port))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token).json(&payload)
        .send().await.map_err(|_| "Thread name save unconfirmed. Refresh before trying again; nothing retried.")?;
    // Includes revision conflicts (409); never surface untrusted response text.
    if !response.status().is_success() { return Err("Thread name changed or save was not confirmed. Refresh before trying again; nothing retried.".into()); }
    response.json().await.map_err(|_| "Thread name response unavailable. Refresh before trying again; nothing retried.".into())
}
fn valid_interrupt_identifiers(thread: &str, request_id: &str) -> bool {
    thread.len() == 64
        && thread.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
        && request_id.len() == 36
        && request_id.bytes().enumerate().all(|(i, c)| {
            if [8, 13, 18, 23].contains(&i) {
                c == b'-'
            } else {
                c.is_ascii_digit() || (b'a'..=b'f').contains(&c)
            }
        })
}
#[tauri::command]
async fn interrupt_agent(thread: String, request_id: String, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    if !valid_interrupt_identifiers(&thread, &request_id) {
        return Err("Invalid stop request identifiers. Nothing attempted.".into());
    }
    let mut state = state.0.lock().await;
    let connection = state.as_mut().ok_or("Connect first. Stop was not requested.")?;
    let child = connection.child.as_mut().ok_or("Disconnected. Stop was not requested; reconnect explicitly.")?;
    if child.try_wait().map_err(|_| "Cannot check SSH. Stop was not requested; reconnect explicitly.")?.is_some() {
        return Err("Disconnected. Stop was not requested; reconnect explicitly.".into());
    }
    // Keep the connection lock through this single fixed POST. Never reconnect,
    // retry or turn the server's requested/unknown/rejected state into 'stopped'.
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(20)).build().map_err(|_| "Cannot create HTTP client. Stop was not requested.")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/interrupt", connection.port))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token)
        .json(&serde_json::json!({"thread":thread,"request_id":request_id}))
        .send().await.map_err(|_| "Stop request outcome unknown. Inspect thread status; do not retry automatically.")?;
    if !response.status().is_success() {
        return Err("Stop request unconfirmed. Inspect thread status; do not retry automatically.".into());
    }
    response.json().await.map_err(|_| "Stop response unavailable. Inspect thread status; do not retry automatically.".into())
}
fn valid_input_answer(payload: &Value) -> bool {
    let (Some(object), Some(thread), Some(id)) = (payload.as_object(), payload["thread"].as_str(), payload["request_id"].as_str()) else { return false; };
    if !valid_interrupt_identifiers(thread, id) { return false; }
    match payload["action"].as_str() {
        Some("deny" | "terminal" | "allow_once" | "switch") => object.len() == 3,
        Some("answer") if object.len() == 4 => payload["choices"].as_array().is_some_and(|rows| {
            (1..=4).contains(&rows.len()) && rows.iter().all(|row| row.as_array().is_some_and(|choices| {
                (1..=4).contains(&choices.len()) && choices.iter().all(|index| index.as_u64().is_some_and(|n| n < 12))
            }))
        }),
        _ => false,
    }
}
#[tauri::command]
async fn answer_input(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    if !valid_input_answer(&payload) { return Err("Invalid input decision".into()); }
    let mut state = state.0.lock().await;
    let connection = state.as_mut().ok_or("Connect first")?;
    let child = connection.child.as_mut().ok_or("Disconnected; nothing sent")?;
    if child.try_wait().map_err(|_| "Cannot check SSH")?.is_some() {
        return Err("Disconnected; nothing sent".into());
    }
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(20)).build().map_err(|_| "Cannot create HTTP client")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/input", connection.port))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token)
        .json(&payload).send().await.map_err(|_| "Input decision unconfirmed; do not retry")?;
    if !response.status().is_success() { return Err("Input decision unavailable".into()); }
    response.json().await.map_err(|_| "Input response unavailable".into())
}
#[tauri::command]
async fn model_select(thread: String, request_id: String, model: String, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    if thread.len() != 64 || !thread.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
        || request_id.len() != 36 || !request_id.bytes().enumerate().all(|(i,c)| if [8,13,18,23].contains(&i) { c == b'-' } else { c.is_ascii_digit() || (b'a'..=b'f').contains(&c) })
        || model.is_empty() || model.len() > 200 || !model.as_bytes()[0].is_ascii_alphanumeric()
        || !model.bytes().all(|c| c.is_ascii_alphanumeric() || b"._:/[]-".contains(&c)) {
        return Err("Invalid model selection".into());
    }
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first")?;
    if connection.child.is_none() { return Err("Disconnected; nothing sent".into()); }
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none()).timeout(Duration::from_secs(20)).build().map_err(|_| "Cannot create HTTP client")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/model", connection.port)).header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token)
        .json(&serde_json::json!({"thread":thread,"request_id":request_id,"model":model})).send().await
        .map_err(|_| "Model selection delivery unknown; inspect status, never retry automatically")?;
    if !response.status().is_success() { return Err("Model selection unconfirmed; inspect status".into()); }
    response.json().await.map_err(|_| "Model selection response unavailable; inspect status".into())
}
#[tauri::command]
async fn reconcile_submission(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    let object = payload.as_object().ok_or("Invalid reconciliation")?;
    let received = match payload["decision"].as_str() { Some("received") => true, Some("close-unresolved") => false, _ => return Err("Invalid decision".into()) };
    let mut fields = vec!["thread", "request_id", "evidence_token", "decision", "reason"];
    if received { fields.push("candidate_uuid"); }
    if object.len() != fields.len() || object.keys().any(|k| !fields.contains(&k.as_str())) { return Err("Invalid fields".into()); }
    for (key, length) in [("thread",64), ("evidence_token",64), ("request_id",36)] {
        let value = payload[key].as_str().ok_or("Invalid identity")?;
        if value.len() != length || !value.bytes().enumerate().all(|(i,c)| if length == 36 && [8,13,18,23].contains(&i) { c == b'-' } else { c.is_ascii_digit() || (b'a'..=b'f').contains(&c) }) { return Err("Invalid identity".into()); }
    }
    if received {
        let value = payload["candidate_uuid"].as_str().ok_or("Invalid candidate")?;
        if value.len() != 36 || !value.bytes().enumerate().all(|(i,c)| if [8,13,18,23].contains(&i) { c == b'-' } else { c.is_ascii_digit() || (b'a'..=b'f').contains(&c) }) { return Err("Invalid candidate".into()); }
    }
    let reason = payload["reason"].as_str().ok_or("Reason required")?;
    if reason.trim().is_empty() || reason.len() > 2000 || reason.chars().any(char::is_control) { return Err("Bounded reason required".into()); }
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first")?;
    if connection.child.is_none() { return Err("Disconnected".into()); }
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none()).timeout(Duration::from_secs(20)).build().map_err(|_| "Cannot create HTTP client")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/reconcile", connection.port)).header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token).json(&payload).send().await.map_err(|_| "Resolution uncertain; inspect status, never retry automatically")?;
    if !response.status().is_success() { return Err("Evidence stale or resolution rejected; review again".into()); }
    response.json().await.map_err(|_| "Resolution response unavailable; inspect status".into())
}
fn valid_voice_instance(value: &Value) -> bool {
    value.as_str().is_some_and(|s| s.len() == 32 && s.bytes().all(|b| b.is_ascii_hexdigit()))
}
#[tauri::command]
async fn dictation_transcribe(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    // Bound IPC before serialization; the Harken server validates encoding, decoded
    // audio size, provider/MIME allowlists and vocabulary again before processing.
    let object = payload.as_object().ok_or("Invalid dictation object")?;
    let fields = ["provider", "audio_base64", "mime", "vocabulary", "context"];
    let cloud = payload["provider"].as_str() != Some("local");
    if object.len() != fields.len() + usize::from(cloud) || !fields.iter().all(|key| object.contains_key(*key))
        || (cloud && !valid_voice_instance(&payload["voice_instance"])) {
        return Err("Invalid dictation fields".into());
    }
    let audio = payload["audio_base64"].as_str().ok_or("Invalid audio encoding")?;
    let vocabulary = payload["vocabulary"].as_str().ok_or("Invalid vocabulary")?;
    if audio.is_empty() || audio.len() > ((10 * 1024 * 1024 + 2) / 3) * 4
        || payload["provider"].as_str().map_or(true, |p| !["local", "openai", "deepgram", "gateway"].contains(&p))
        || payload["mime"].as_str().map_or(true, |m| !["audio/webm", "audio/mp4", "audio/ogg", "audio/wav"].contains(&m))
        || !payload["context"].is_boolean() || vocabulary.len() > 1000
        || vocabulary.split_whitespace().count() > 80
        || vocabulary.chars().any(|c| c < ' ' && c != '\n') {
        return Err("Invalid bounded dictation request".into());
    }
    let body = serde_json::to_vec(&payload).map_err(|_| "Invalid dictation JSON")?;
    if body.len() > 14 * 1024 * 1024 { return Err("Dictation body exceeds 14 MiB".into()); }
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first. Nothing transcribed.")?;
    if connection.child.is_none() { return Err("Disconnected. Reconnect explicitly.".into()); }
    let port = connection.port;
    let token = connection.token.clone();
    drop(state); // Keep polling and explicit disconnect responsive during transcription.
    // One fixed authenticated POST, no redirects, proxy, reconnect or retry.
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(110)).build().map_err(|_| "Cannot create HTTP client")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/dictation", port))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&token).header(reqwest::header::CONTENT_TYPE, "application/json")
        .body(body).send().await.map_err(|_| "Transcription not confirmed; no automatic retry.")?;
    if !response.status().is_success() { return Err("Transcription failed; check Harken server provider configuration. No automatic retry.".into()); }
    response.json().await.map_err(|_| "Invalid transcription response; no automatic retry.".into())
}
#[tauri::command]
async fn speech_synthesize(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    // Read-back through the server's voice gateway provider: bounded text in, WAV out. One fixed
    // authenticated POST, no redirects, proxy, reconnect or retry; the server validates again.
    let object = payload.as_object().ok_or("Invalid speech object")?;
    if object.keys().any(|k| !["provider", "text", "voice", "voice_instance"].contains(&k.as_str()))
        || !valid_voice_instance(&payload["voice_instance"]) { return Err("Invalid speech fields".into()); }
    // The optional voice is a plain name; the server only accepts ones the host owner allowed.
    if let Some(voice) = object.get("voice") {
        if !voice.as_str().map_or(false, |v| !v.is_empty() && v.len() <= 100 && v.chars().all(|c| c.is_ascii_alphanumeric() || "._:/[]-".contains(c))) { return Err("Invalid voice".into()); }
    }
    let text = payload["text"].as_str().ok_or("Invalid speech text")?;
    if payload["provider"].as_str() != Some("gateway") || text.trim().is_empty() || text.chars().count() > 1500
        || text.chars().any(|c| c < ' ' && c != '\n' && c != '\t') {
        return Err("Invalid bounded speech request".into());
    }
    let body = serde_json::to_vec(&payload).map_err(|_| "Invalid speech JSON")?;
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first. Nothing spoken.")?;
    if connection.child.is_none() { return Err("Disconnected. Reconnect explicitly.".into()); }
    let port = connection.port;
    let token = connection.token.clone();
    drop(state);
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(75)).build().map_err(|_| "Cannot create HTTP client")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/speech", port))
        .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&token).header(reqwest::header::CONTENT_TYPE, "application/json")
        .body(body).send().await.map_err(|_| "Read-back not confirmed; no automatic retry.")?;
    if !response.status().is_success() { return Err("Read-back failed; check the Harken server gateway configuration. No automatic retry.".into()); }
    response.json().await.map_err(|_| "Invalid read-back response; no automatic retry.".into())
}
#[tauri::command]
async fn upload_attachment(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    let object = payload.as_object().ok_or("Invalid screenshot")?;
    let fields = ["thread", "upload_id", "mime", "data_base64"];
    if object.len() != fields.len() || object.keys().any(|k| !fields.contains(&k.as_str()))
        || payload["thread"].as_str().map_or(true, |s| s.len() != 64 || !s.bytes().all(|c| c.is_ascii_hexdigit()))
        || payload["upload_id"].as_str().map_or(true, |s| s.len() != 36)
        || payload["mime"].as_str().map_or(true, |s| !["image/png", "image/jpeg"].contains(&s))
        || payload["data_base64"].as_str().map_or(true, |s| s.is_empty() || s.len() > 6990508) {
        return Err("Use one PNG/JPEG screenshot up to 5 MiB".into());
    }
    let state = state.0.lock().await;
    let connection = state.as_ref().ok_or("Connect first")?;
    if connection.child.is_none() { return Err("Disconnected; nothing uploaded".into()); }
    let client = reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none()).timeout(Duration::from_secs(30)).build().map_err(|_| "Cannot create HTTP client")?;
    let response = client.post(format!("http://127.0.0.1:{}/api/attachments", connection.port)).header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token).json(&payload).send().await.map_err(|_| "Upload unconfirmed; prompt not sent")?;
    if !response.status().is_success() { return Err("Screenshot rejected; prompt not sent".into()); }
    response.json().await.map_err(|_| "Upload response unavailable; prompt not sent".into())
}
const MAX_MUSIC_BYTES: usize = 256 * 1024 * 1024;
const MAX_MUSIC_BASE64: usize = ((MAX_MUSIC_BYTES + 2) / 3) * 4;
const MAX_MUSIC_CHUNK: usize = 1024 * 1024;
const MAX_MUSIC_SETTINGS: usize = 64 * 1024;

struct MusicConnection {
    port: u16,
    token: String,
    tunnel_identity: Arc<()>,
}
impl MusicConnection {
    fn snapshot(connection: &Connection) -> Self {
        Self {
            port: connection.port,
            token: connection.token.clone(),
            tunnel_identity: Arc::clone(&connection.tunnel_identity),
        }
    }
    fn matches(&self, connection: &Connection) -> bool {
        Arc::ptr_eq(&self.tunnel_identity, &connection.tunnel_identity)
            && self.port == connection.port && self.token == connection.token
    }
}
async fn finish_music_request(state: &Backend, snapshot: &MusicConnection, result: Result<Value, String>) -> Result<Value, String> {
    let state = state.0.lock().await;
    if !state.as_ref().map_or(false, |connection| connection.child.is_some() && snapshot.matches(connection)) {
        return Err("Music connection changed. Refresh after reconnecting; nothing retried.".into());
    }
    result
}

fn valid_music_uuid(id: &str) -> bool {
    id.len() == 36 && id.bytes().enumerate().all(|(index, byte)| {
        if [8, 13, 18, 23].contains(&index) { byte == b'-' }
        else { byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte) }
    })
}
fn valid_music_mime(mime: &str) -> bool {
    ["audio/mpeg", "audio/mp4", "audio/aac", "audio/wav", "audio/ogg", "audio/flac"].contains(&mime)
}
fn music_settings_body(payload: &Value) -> Result<Vec<u8>, String> {
    let body = serde_json::to_vec(payload).map_err(|_| "Invalid music settings JSON.")?;
    if body.len() > MAX_MUSIC_SETTINGS { return Err("Music settings exceed 64 KiB. Nothing saved.".into()); }
    Ok(body)
}
fn music_base64_size(encoded_len: usize, padding: usize) -> Option<usize> {
    if encoded_len == 0 || encoded_len > MAX_MUSIC_BASE64 || encoded_len % 4 != 0 || padding > 2 {
        return None;
    }
    let size = (encoded_len / 4 * 3).checked_sub(padding)?;
    if size == 0 || size > MAX_MUSIC_BYTES { None } else { Some(size) }
}
fn music_upload_body(payload: &Value) -> Result<(String, Vec<u8>), String> {
    let object = payload.as_object().ok_or("Invalid music upload object.")?;
    let fields = ["upload_id", "name", "mime", "data_base64"];
    if object.len() != fields.len() || object.keys().any(|key| !fields.contains(&key.as_str())) {
        return Err("Invalid music upload fields.".into());
    }
    let upload_id = payload["upload_id"].as_str().ok_or("Invalid music upload ID.")?;
    let name = payload["name"].as_str().ok_or("Invalid music display name.")?;
    let mime = payload["mime"].as_str().ok_or("Invalid music MIME type.")?;
    let encoded = payload["data_base64"].as_str().ok_or("Invalid music base64 data.")?;
    if !valid_music_uuid(upload_id) || name.trim().is_empty() || name.len() > 512
        || name.chars().any(|c| c.is_control() || c == '/' || c == '\\') || !valid_music_mime(mime) {
        return Err("Invalid bounded music metadata. Nothing uploaded.".into());
    }
    let padding = if encoded.ends_with("==") { 2 } else if encoded.ends_with('=') { 1 } else { 0 };
    let size = music_base64_size(encoded.len(), padding).ok_or("Music must be nonempty and at most 256 MiB.")?;
    let body = base64::engine::general_purpose::STANDARD.decode(encoded).map_err(|_| "Invalid music base64 data.")?;
    if body.len() != size || body.len() > MAX_MUSIC_BYTES { return Err("Invalid bounded music data.".into()); }
    let query = url::form_urlencoded::Serializer::new(String::new())
        .append_pair("upload_id", upload_id).append_pair("name", name).append_pair("mime", mime).finish();
    Ok((format!("/api/music/upload?{}", query), body))
}
fn music_audio_end(id: &str, offset: u64, length: u64) -> Result<u64, String> {
    if !valid_music_uuid(id) || offset > MAX_MUSIC_BYTES as u64 || !(1..=MAX_MUSIC_CHUNK as u64).contains(&length) {
        return Err("Invalid bounded music audio request.".into());
    }
    Ok(offset + length - 1)
}
fn music_decimal(value: &str) -> Option<u64> {
    if value.is_empty() || value.len() > 20 || !value.bytes().all(|c| c.is_ascii_digit()) { return None; }
    value.parse().ok()
}
fn music_audio_response_size(status: u16, mime: &str, content_length: Option<&str>, content_range: Option<&str>, offset: u64, length: u64) -> Result<Option<usize>, String> {
    let invalid = "Invalid bounded music audio response.";
    if !valid_music_mime(mime) || offset > MAX_MUSIC_BYTES as u64 || !(1..=MAX_MUSIC_CHUNK as u64).contains(&length) {
        return Err(invalid.into());
    }
    let declared = match content_length {
        Some(value) => Some(music_decimal(value).filter(|size| *size <= length).ok_or(invalid)? as usize),
        None => None,
    };
    match status {
        200 if offset == 0 && content_range.is_none() => Ok(declared),
        206 => {
            let value = content_range.and_then(|value| value.strip_prefix("bytes ")).ok_or(invalid)?;
            let (bounds, total) = value.split_once('/').ok_or(invalid)?;
            let (start, end) = bounds.split_once('-').ok_or(invalid)?;
            let start = music_decimal(start).ok_or(invalid)?;
            let end = music_decimal(end).ok_or(invalid)?;
            let total = music_decimal(total).ok_or(invalid)?;
            if start != offset || end < start || end - start >= length || end >= total || total > MAX_MUSIC_BYTES as u64 {
                return Err(invalid.into());
            }
            let size = (end - start + 1) as usize;
            if declared.map_or(false, |declared| declared != size) { return Err(invalid.into()); }
            Ok(Some(size))
        }
        _ => Err(invalid.into()),
    }
}
fn music_client(timeout: Duration) -> Result<reqwest::Client, String> {
    reqwest::Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
        .retry(reqwest::retry::never()).timeout(timeout).build().map_err(|_| "Cannot create HTTP client.".into())
}
async fn bounded_music_body(response: &mut reqwest::Response, limit: usize) -> Result<Vec<u8>, String> {
    if response.content_length().map_or(false, |size| size > limit as u64) {
        return Err("Music response exceeds its size limit.".into());
    }
    let mut body = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| "Music response unavailable; nothing retried.")? {
        if chunk.len() > limit - body.len() { return Err("Music response exceeds its size limit.".into()); }
        body.extend_from_slice(&chunk);
    }
    Ok(body)
}
async fn music_json_response(mut response: reqwest::Response) -> Result<Value, String> {
    if !response.status().is_success() { return Err("Music request not confirmed. Refresh before trying again; nothing retried.".into()); }
    let body = bounded_music_body(&mut response, MAX_MUSIC_CHUNK).await?;
    serde_json::from_slice(&body).map_err(|_| "Invalid music response. Refresh; nothing retried.".into())
}
#[tauri::command]
async fn music_settings(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    let body = music_settings_body(&payload)?;
    let connection = {
        let state = state.0.lock().await;
        let connection = state.as_ref().ok_or("Connect first. Nothing saved.")?;
        if connection.child.is_none() { return Err("Disconnected. Nothing saved; reconnect explicitly.".into()); }
        MusicConnection::snapshot(connection)
    };
    // Network I/O never holds the backend lock or restarts/retries the tunnel.
    let result = async {
        let response = music_client(Duration::from_secs(20))?
            .post(format!("http://127.0.0.1:{}/api/music/settings", connection.port))
            .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token)
            .header(reqwest::header::CONTENT_TYPE, "application/json").body(body).send().await
            .map_err(|_| "Music settings save unconfirmed. Refresh; nothing retried.")?;
        music_json_response(response).await
    }.await;
    finish_music_request(&state, &connection, result).await
}
#[tauri::command]
async fn music_upload(payload: Value, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    let (path, body) = music_upload_body(&payload)?;
    drop(payload); // Release the large IPC base64 buffer before awaiting network I/O.
    let connection = {
        let state = state.0.lock().await;
        let connection = state.as_ref().ok_or("Connect first. Nothing uploaded.")?;
        if connection.child.is_none() { return Err("Disconnected. Nothing uploaded; reconnect explicitly.".into()); }
        MusicConnection::snapshot(connection)
    };
    let result = async {
        let response = music_client(Duration::from_secs(180))?
            .post(format!("http://127.0.0.1:{}{}", connection.port, path))
            .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token)
            .header(reqwest::header::CONTENT_TYPE, "application/octet-stream").body(body).send().await
            .map_err(|_| "Music upload unconfirmed. Refresh the library; nothing retried.")?;
        music_json_response(response).await
    }.await;
    finish_music_request(&state, &connection, result).await
}
#[tauri::command]
async fn music_audio(id: String, offset: u64, length: u64, state: tauri::State<'_, Backend>) -> Result<Value, String> {
    let end = music_audio_end(&id, offset, length)?;
    let connection = {
        let state = state.0.lock().await;
        let connection = state.as_ref().ok_or("Connect first. No music fetched.")?;
        if connection.child.is_none() { return Err("Disconnected. Reconnect explicitly.".into()); }
        MusicConnection::snapshot(connection)
    };
    let result = async {
        let mut response = music_client(Duration::from_secs(30))?
            .get(format!("http://127.0.0.1:{}/api/music/audio/{}", connection.port, id))
            .header(reqwest::header::HOST, "127.0.0.1:4317").bearer_auth(&connection.token)
            .header(reqwest::header::RANGE, format!("bytes={}-{}", offset, end)).send().await
            .map_err(|_| "Music audio unavailable; nothing retried.")?;
        // Validate headers before reading. Even chunked responses without a declared
        // length are accumulated incrementally and never beyond the requested limit.
        let headers = response.headers();
        let mime = headers.get(reqwest::header::CONTENT_TYPE).ok_or("Missing music audio MIME type.")?
            .to_str().map_err(|_| "Invalid music audio MIME type.")?.to_owned();
        let content_length = headers.get(reqwest::header::CONTENT_LENGTH)
            .map(|value| value.to_str()).transpose().map_err(|_| "Invalid music content length.")?;
        let content_range = headers.get(reqwest::header::CONTENT_RANGE)
            .map(|value| value.to_str()).transpose().map_err(|_| "Invalid music content range.")?;
        let expected = music_audio_response_size(response.status().as_u16(), &mime, content_length, content_range, offset, length)?;
        let body = bounded_music_body(&mut response, length as usize).await?;
        if expected.map_or(false, |size| size != body.len()) { return Err("Music audio response length mismatch.".into()); }
        Ok(serde_json::json!({"mime": mime, "data_base64": base64::engine::general_purpose::STANDARD.encode(&body)}))
    }.await;
    finish_music_request(&state, &connection, result).await
}
fn main() {
    tauri::Builder::default()
        .manage(Backend::default())
        .manage(native_stt::Shared::default())
        .manage(native_voice::Shared::default())
        .invoke_handler(tauri::generate_handler![open_external, app_info, connect, disconnect, get_json, send_prompt, reorder_threads, project_prs_seen, thread_activity, thread_name, interrupt_agent, model_select, answer_input, reconcile_submission, dictation_transcribe, speech_synthesize, upload_attachment, music_settings, music_upload, music_audio, native_stt::native_stt_status, native_stt::native_stt_prepare, native_stt::native_stt_start, native_stt::native_stt_stop, native_stt::native_stt_transcribe, native_stt::native_stt_wav, native_stt::native_stt_level, native_stt::native_stt_devices, native_stt::native_stt_set_device, native_stt::native_stt_keep_warm,
            native_stt::native_stt_discard, native_voice::native_voices, native_voice::native_speak, native_voice::native_speak_stop])
        .build(tauri::generate_context!())
        .expect("Cannot initialize Harken")
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                // The connection's Drop implementation reaps only our SSH child.
                tauri::async_runtime::block_on(async {
                    *app.state::<Backend>().0.lock().await = None;
                });
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn one_shot_input_routes_and_fields() {
        let thread = "a".repeat(64);
        let path = format!("/api/input?thread={thread}");
        assert!(route(&path).is_ok());
        assert!(route(&format!("{path}&action=switch")).is_err());
        let mut value = serde_json::json!({"thread":thread, "request_id":"10000000-0000-4000-8000-000000000001", "action":"switch"});
        assert!(valid_input_answer(&value));
        value["action"] = serde_json::json!("answer");
        assert!(!valid_input_answer(&value));
        value["choices"] = serde_json::json!([[0, 1], [1]]);
        assert!(valid_input_answer(&value));
        value["updatedPermissions"] = serde_json::json!([]);
        assert!(!valid_input_answer(&value));
    }

    fn music_test_connection() -> Connection {
        Connection {
            target: "music-test-host".into(),
            remote_uid: 1000,
            token: "music-test-token".into(),
            child: None,
            port: 54321,
            retry_after: Instant::now(),
            tunnel_identity: Arc::new(()),
        }
    }
    #[test]
    fn music_snapshot_matches_only_its_exact_tunnel() {
        let connection = music_test_connection();
        let snapshot = MusicConnection::snapshot(&connection);
        assert!(snapshot.matches(&connection));
        let replacement = music_test_connection();
        assert_eq!(connection.target, replacement.target);
        assert_eq!(connection.token, replacement.token);
        assert_eq!(connection.port, replacement.port);
        assert!(!snapshot.matches(&replacement));
    }
    #[test]
    fn music_snapshot_is_invalidated_on_stop_before_any_restart() {
        // No child or socket is created: stop() is also start()'s first step.
        let mut connection = music_test_connection();
        let original = MusicConnection::snapshot(&connection);
        connection.stop();
        assert!(!original.matches(&connection));
        let restarted = MusicConnection::snapshot(&connection);
        assert!(restarted.matches(&connection));
        connection.stop();
        assert!(!original.matches(&connection));
        assert!(!restarted.matches(&connection));
    }
    #[test]
    fn music_snapshot_rejects_changed_port_or_credentials() {
        let mut connection = music_test_connection();
        let snapshot = MusicConnection::snapshot(&connection);
        connection.port += 1;
        assert!(!snapshot.matches(&connection));
        connection.port = snapshot.port;
        connection.token.push('x');
        assert!(!snapshot.matches(&connection));
    }
    #[test]
    fn music_snapshot_drop_does_not_stop_or_invalidate_connection() {
        let connection = music_test_connection();
        let snapshot = MusicConnection::snapshot(&connection);
        let other_snapshot = MusicConnection::snapshot(&connection);
        drop(other_snapshot);
        assert!(snapshot.matches(&connection));
        assert_eq!(Arc::strong_count(&connection.tunnel_identity), 2);
    }

    #[test]
    fn thread_order_discovery_error_requires_exact_status_and_code() {
        let body = serde_json::json!({"code":"discovery_incomplete","error":"untrusted server text"});
        assert_eq!(thread_order_error(503, Some(&body)), serde_json::json!({"code":"discovery_incomplete"}));
        let generic = serde_json::json!("Thread order changed or save was not confirmed. Refresh before trying again.");
        for status in [400, 401, 409, 500] {
            assert_eq!(thread_order_error(status, Some(&body)), generic);
        }
        for body in [serde_json::json!(null), serde_json::json!([]), serde_json::json!({}),
                     serde_json::json!({"code":true}), serde_json::json!({"code":"other"})] {
            assert_eq!(thread_order_error(503, Some(&body)), generic);
        }
        assert_eq!(thread_order_error(503, None), generic);
    }
    #[test]
    fn interrupt_identifiers_accept_exact_lowercase_hex_and_uuid() {
        let thread = "0123456789abcdef".repeat(4);
        for request_id in ["01234567-89ab-cdef-0123-456789abcdef", "00000000-0000-0000-0000-000000000000", "ffffffff-ffff-ffff-ffff-ffffffffffff"] {
            assert!(valid_interrupt_identifiers(&thread, request_id));
        }
    }
    #[test]
    fn interrupt_identifiers_reject_invalid_threads() {
        let thread = "0123456789abcdef".repeat(4);
        let request_id = "01234567-89ab-cdef-0123-456789abcdef";
        for invalid in [String::new(), "a".repeat(63), "a".repeat(65), thread.to_ascii_uppercase(), format!("{}\n", &thread[..63]), format!(" {}", &thread[..63]), format!("{}g", &thread[..63]), format!("{}\u{00e9}", &thread[..62])] {
            assert!(!valid_interrupt_identifiers(&invalid, request_id), "{:?}", invalid);
        }
    }
    #[test]
    fn interrupt_identifiers_reject_noncanonical_uuids() {
        let thread = "a".repeat(64);
        let request_id = "01234567-89ab-cdef-0123-456789abcdef";
        for invalid in [String::new(), request_id[..35].into(), format!("{}0", request_id), request_id.to_ascii_uppercase(), request_id.replace('-', ""), format!("{{{}}}", request_id), format!("{}\n", &request_id[..35]), format!("{}\u{00e9}", &request_id[..34])] {
            assert!(!valid_interrupt_identifiers(&thread, &invalid), "{:?}", invalid);
        }
        for index in 0..request_id.len() {
            let mut invalid = request_id.to_owned();
            invalid.replace_range(index..index + 1, if [8, 13, 18, 23].contains(&index) { "0" } else { "-" });
            assert!(!valid_interrupt_identifiers(&thread, &invalid), "{:?}", invalid);
            invalid.replace_range(index..index + 1, "g");
            assert!(!valid_interrupt_identifiers(&thread, &invalid), "{:?}", invalid);
        }
    }
    #[test]
    fn personal_skill_policy_requires_exact_command_names() {
        let policy = serde_json::json!({"allowed_skills":["/pr", "/plugin:review", "/team-1:review_code", "/0"]});
        for text in ["/pr", "/pr raise", "/plugin:review", "/plugin:review check this", "/team-1:review_code", "/0", "/pr ordinary \u{00e9}\u{4e2d} text", "/pr two  internal spaces"] {
            assert!(allowed_personal_skill(text, &policy), "{:?}", text);
        }
        for text in ["/PR", "/pr-extra", "/pr:review", "/plugin", "/plugin:reviewer", "/team-1", "/pr/raise", "ordinary text"] {
            assert!(!allowed_personal_skill(text, &policy), "{:?}", text);
        }
        assert!(!allowed_personal_skill("/pr", &serde_json::json!({"allowed_skills":["/pr-extra", "/pr:review"]})));
        assert!(!allowed_personal_skill("/pr", &serde_json::json!({"allowed_skills":[]})));
    }
    #[test]
    fn personal_skill_policy_rejects_malformed_values() {
        for policy in [
            serde_json::json!(null), serde_json::json!([]), serde_json::json!({}),
            serde_json::json!({"allowed_skills":null}), serde_json::json!({"allowed_skills":true}),
            serde_json::json!({"allowed_skills":"/pr"}), serde_json::json!({"allowed_skills":{"/pr":true}}),
        ] {
            assert!(!allowed_personal_skill("/pr", &policy), "{:?}", policy);
        }
        for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(1), serde_json::json!([]), serde_json::json!({})] {
            assert!(!allowed_personal_skill("/pr", &serde_json::json!({"allowed_skills":["/pr", invalid]})));
        }
        for name in ["", "/", "pr", "//pr", "/:pr", "/pr:", "/pr::review", "/_pr", "/-pr", "/pr:_review", "/pr:-review", "/pr.name", "/pr/name", "/pr name", " /pr", "/pr ", "/pr\n", "/pr\t", "/pr\u{007f}", "/pr\u{0085}", "/pr\u{2028}", "/pr\u{2029}", "/\u{00e9}"] {
            assert!(!valid_personal_skill_name(name), "{:?}", name);
            assert!(!allowed_personal_skill("/pr", &serde_json::json!({"allowed_skills":["/pr", name]})), "{:?}", name);
        }
    }
    #[test]
    fn personal_skill_policy_is_bounded() {
        let longest = format!("/{}", "a".repeat(80));
        let too_long = format!("{}a", longest);
        assert!(valid_personal_skill_name(&longest));
        assert!(allowed_personal_skill(&longest, &serde_json::json!({"allowed_skills":[longest.clone()]})));
        assert!(!valid_personal_skill_name(&too_long));
        assert!(!allowed_personal_skill("/pr", &serde_json::json!({"allowed_skills":["/pr", too_long]})));
        let mut entries: Vec<String> = (0..63).map(|i| format!("/skill{}", i)).collect();
        entries.push("/pr".into());
        assert!(allowed_personal_skill("/pr", &serde_json::json!({"allowed_skills":entries.clone()})));
        entries.push("/extra".into());
        assert!(!allowed_personal_skill("/pr", &serde_json::json!({"allowed_skills":entries})));
    }
    #[test]
    fn personal_skill_invocations_are_strict_single_lines() {
        let policy = serde_json::json!({"allowed_skills":["/pr"]});
        for text in [" /pr", "/pr ", "\t/pr", "/pr\n", "/pr  raise", "/pr \u{00a0}raise", "/pr\u{00a0}raise", "/pr raise ", "/pr\n/clear", "/pr raise\rnext", "/pr\targ", "/pr arg\u{2028}next", "/pr arg\u{2029}next"] {
            assert!(!allowed_personal_skill(text, &policy), "{:?}", text);
        }
        for code in (0..=31).chain(127..=159) {
            let text = format!("/pr arg{}next", char::from_u32(code).unwrap());
            assert!(!allowed_personal_skill(&text, &policy), "{:?}", text);
        }
    }
    #[test]
    fn personal_skill_policy_cannot_authorize_builtins() {
        for name in [
            "clear", "compact", "cost", "context", "rename", "model", "exit", "quit", "help",
            "status", "config", "settings", "permissions", "permission", "allowed-tools",
            "add-dir", "agents", "mcp", "plugin", "plugins", "hooks", "init", "login", "logout",
            "ide", "terminal-setup", "vim", "sandbox", "resume", "fork", "rewind", "reset",
            "restore", "teleport", "remote-control", "remote-env", "export", "feedback", "bug",
            "doctor", "release-notes", "theme", "output-style", "memory", "plan", "fast", "voice",
            "tasks", "todos", "usage", "upgrade", "install-github-app", "install-slack-app",
            "keybindings", "keybindings-help", "desktop", "mobile",
        ] {
            for token in [format!("/{}", name), format!("/{}", name.to_ascii_uppercase())] {
                let policy = serde_json::json!({"allowed_skills":["/pr", token.clone()]});
                assert!(!valid_personal_skill_name(&token), "{}", token);
                assert!(!allowed_personal_skill(&token, &policy), "{}", token);
                assert!(!allowed_personal_skill("/pr", &policy), "{}", token);
            }
        }
        let policy = serde_json::json!({"allowed_skills":["/pr"]});
        for text in ["/clear yes", " /clear", "/clear\n", "/compact now", "/compact ", "/rename", "/rename ", "/rename\tname", "/model other"] {
            assert!(!allowed_personal_skill(text, &policy), "{:?}", text);
        }
        assert!(valid_rename("/rename New thread"));
        assert!(!valid_rename("/rename "));
        assert!(!valid_rename("/rename New\nthread"));
    }
    #[test]
    fn external_links_are_http_only() {
        for value in ["https://example.com/file.pptx", "http://host.example:8080/report"] {
            assert!(validated_external_url(value).is_ok());
        }
        for value in ["javascript:alert(1)", "file:///secret", "data:text/html,x", "https://user:pass@example.com", "https://example.com/\nrun", "--option"] {
            assert!(validated_external_url(value).is_err());
        }
    }
    #[test]
    fn preview_versions_require_same_major_minor_and_protocol() {
        for version in ["0.4.0", "0.4.1", "0.4.99", "0.4.2-rc.1+build.4"] {
            assert!(validate_health(&serde_json::json!({"server_version":version, "protocol_version":1})).is_ok(), "{}", version);
        }
        for version in ["0.2.3", "0.3.0", "1.4.1", "0.1.9", "0.4", "0.4.01", "v0.4.1", "0.4.1junk", "0.4.1\n", "0.4.1-01", "0.4.1+", "0.4.18446744073709551616", ""] {
            assert!(validate_health(&serde_json::json!({"server_version":version, "protocol_version":1})).is_err(), "{}", version);
        }
        for protocol in [serde_json::json!(null), serde_json::json!("1"), serde_json::json!(true), serde_json::json!(2)] {
            assert!(validate_health(&serde_json::json!({"server_version":"0.4.0", "protocol_version":protocol})).is_err());
        }
        assert!(validate_health(&serde_json::json!({"server_version":env!("CARGO_PKG_VERSION"), "protocol_version":1})).is_ok());
        for value in [serde_json::json!({}), serde_json::json!({"server_version":"0.1.0", "protocol_version":1}), serde_json::json!({"server_version":env!("CARGO_PKG_VERSION"), "protocol_version":2})] {
            let error = validate_health(&value).unwrap_err();
            assert!(error.contains(env!("CARGO_PKG_VERSION")));
            assert!(error.contains("Install matching"));
        }
        assert!(route("/api/health").is_ok());
        assert_eq!(app_info()["version"], env!("CARGO_PKG_VERSION"));
    }
    #[test]
    fn private_forward_uses_only_the_paired_uid() {
        let secret = "a".repeat(43);
        let (uid, token) = pairing(&format!("1234:{secret}")).unwrap();
        assert_eq!(token, secret);
        assert_eq!(forward_spec(55555, uid), "127.0.0.1:55555:/run/user/1234/harken-4317.sock");
        for bad in ["", "+1", "01", "-2", "../1", "1:2", "1/", "4294967295", "4294967296"] {
            assert!(pairing(&format!("{bad}:{secret}")).is_err());
        }
        assert!(pairing(&secret).is_err());
        assert!(pairing("1:short").is_err());
        assert!(pairing(&format!("1:{}!", &secret[1..])).is_err());
    }
    #[test]
    fn invalid_repairing_drops_previous_connection() {
        for (target, code) in [("fixture", "legacy-token"), ("-bad", "invalid")] {
            let mut state = Some(music_test_connection());
            assert!(begin_pairing(&mut state, target, code).is_err());
            assert!(state.is_none());
        }
    }
    #[test]
    fn targets_are_not_options() {
        for target in [
            "-oProxyCommand=bad",
            "a b",
            "u@-host",
            "a;cmd",
            "a\nb",
            "a@@b",
            "",
        ] {
            assert!(validate(target, "token").is_err());
        }
        assert!(validate("user@host.example", "abc_123").is_ok());
    }
    #[test]
    fn search_routes_are_bounded_and_exact() {
        for path in ["/api/search?q=hello", "/api/search?q=literal%20phrase&offset=0&limit=20", "/api/search/exchange?token=abc_DEF-123.signature"] {
            assert!(route(path).is_ok(), "{}", path);
        }
        for path in ["/api/search", "/api/search?q=", "/api/search?q=x&q=y", "/api/search?q=x&path=secret", "/api/search?q=x&offset=10001", "/api/search?q=x&limit=0", "/api/search?q=x&limit=51", "/api/search?q=%0A", "/api/search/exchange?token=", "/api/search/exchange?token=abc&path=x", "/api/search/exchange?token=../secret", "/api/search/../send?q=x"] {
            assert!(route(path).is_err(), "{}", path);
        }
    }
    #[test]
    fn optional_view_errors_do_not_reset_tunnel() {
        let path = format!("/api/project-prs?thread={}", "a".repeat(64));
        assert!(optional_read_error(&path, "Harken server returned HTTP 404 while requesting /api/project-prs."));
        assert!(optional_read_error(&path, "Harken server returned HTTP 503 while requesting /api/project-prs."));
        assert!(!optional_read_error(&path, "Harken server rejected the token."));
        assert!(!optional_read_error(&path, "Harken server unavailable."));
        assert!(!optional_read_error("/api/threads", "Harken server returned HTTP 503 while requesting /api/threads."));
        assert!(optional_read_error("/api/search/exchange?token=expired", "Harken server returned HTTP 410 while requesting /api/search/exchange."));
        assert!(!optional_read_error("/api/search/exchange?token=expired", "Harken server rejected the token."));
    }
    #[test]
    fn code_source_route_is_exact_and_optional() {
        let path = format!("/api/code?thread={}&source={}", "a".repeat(64), "b".repeat(64));
        assert!(route(&path).is_ok());
        assert!(optional_read_error(&path, "Harken server returned HTTP 404 while requesting /api/code."));
        for query in ["thread=a&source=b", "thread=a&path=src/file.py", "url=https://example.com", "source=b", "thread=a&thread=b"] {
            assert!(route(&format!("/api/code?{}", query)).is_err());
        }
        assert!(route(&format!("{}&extra=1", path)).is_err());
        assert!(route(&format!("{}&thread={}", path, "a".repeat(64))).is_err());
        assert!(route(&format!("/api/code?thread={}&source={}", "a".repeat(64), "B".repeat(64))).is_err());
    }

    #[test]
    fn project_files_route_is_bounded_exact_and_optional() {
        let prefix = format!("/api/project-files?thread={}&path=", "a".repeat(64));
        for relative in ["", "src", "src%2Fnew%20file.py", "src/new+file.py", "a%2Bb.txt"] {
            assert!(route(&format!("{}{}", prefix, relative)).is_ok(), "{}", relative);
        }
        assert!(route(&format!("/api/project-files?path=src&thread={}", "a".repeat(64))).is_ok());
        for relative in ["../x", "/etc/passwd", "%2Fetc%2Fpasswd", "a%5Cb", "a%00b", "%252e%252e%252fx",
                         "%ZZ", "%FF", "a//b", "a/./b", "a/../b", ".env", "a#fragment", "a?query", "a ",
                         "a&path=b", "a&root=x", "a&thread=b", "a%7Fb", "a%0Ab", "a%25b"] {
            assert!(route(&format!("{}{}", prefix, relative)).is_err(), "{}", relative);
        }
        for relative in ["a".repeat(129), vec!["a"; 33].join("/"), vec!["a".repeat(127); 5].join("/")] {
            assert!(route(&format!("{}{}", prefix, relative)).is_err());
        }
        for path in ["/api/project-files", "/api/project-files/", "/api/project-files?url=https://example.com",
                     "/api/project-files?thread=abc&path=", "/api/project-files?thread=a&%70ath=x"] {
            assert!(route(path).is_err(), "{}", path);
        }
        assert!(route(&format!("/api/project-files?thread={}&path=", "A".repeat(64))).is_err());
        assert!(optional_read_error(&prefix, "Harken server returned HTTP 403 while requesting /api/project-files."));
        assert!(optional_read_error(&prefix, "Harken server returned HTTP 415 while requesting /api/project-files."));
        assert!(!optional_read_error(&prefix, "Harken server rejected the token."));
        assert!(!optional_read_error(&prefix, "Harken server unavailable."));
    }

    #[test]
    fn project_policy_denial_mapper_is_optional_but_host_and_auth_errors_are_not() {
        let path = format!("/api/project-files?thread={}&path=secrets.txt", "a".repeat(64));
        let blocked = br#"{"error": "Project path blocked by safety policy"}"#;
        let mapped = read_http_error(403, &path, Some(blocked));
        assert_eq!(mapped, "Harken server returned HTTP 403 while requesting /api/project-files.");
        assert!(optional_read_error(&path, &mapped));
        for body in [None, Some(br#"{"error":"Host not allowed"}"#.as_slice()),
                     Some(br#"{"error":"Project path blocked by safety policy","extra":true}"#.as_slice()),
                     Some(br#"{"error":"Project path blocked by safety policy"}garbage"#.as_slice())] {
            let mapped = read_http_error(403, &path, body);
            assert!(mapped.starts_with("Harken server refused the HTTP Host/origin"));
            assert!(!optional_read_error(&path, &mapped));
        }
        let oversized = vec![b' '; 1025];
        assert!(!optional_read_error(&path, &read_http_error(403, &path, Some(&oversized))));
        assert!(!optional_read_error(&path, &read_http_error(401, &path, Some(blocked))));
        let other = "/api/code?thread=a&source=b";
        assert!(read_http_error(403, other, Some(blocked)).starts_with("Harken server refused"));
        assert!(read_http_error(403, "/api/project-files?thread=a&path=", Some(blocked)).starts_with("Harken server refused"));
    }

    #[test]
    fn project_pr_routes_are_exact() {
        assert!(route(&format!("/api/project-prs?thread={}", "a".repeat(64))).is_ok());
        for path in ["/api/project-prs", "/api/project-prs?thread=abc", "/api/project-prs?thread=../secret", "/api/project-prs?thread=a&path=x", "/api/project-prs?url=https://example.com"] {
            assert!(route(path).is_err());
        }
        assert!(route(&format!("/api/project-prs?thread={}&thread={}", "a".repeat(64), "a".repeat(64))).is_err());
    }
    #[test]
    fn thread_order_payload_is_exact_and_bounded() {
        let id = "a".repeat(64); let revision = "b".repeat(32);
        assert!(valid_thread_order(&serde_json::json!({"thread_ids":[id],"revision":revision})));
        assert!(!valid_thread_order(&serde_json::json!({"thread_ids":[id,id],"revision":revision})));
        assert!(!valid_thread_order(&serde_json::json!({"thread_ids":["bad"],"revision":revision})));
        assert!(!valid_thread_order(&serde_json::json!({"thread_ids":[id],"revision":"bad"})));
        assert!(!valid_thread_order(&serde_json::json!({"thread_ids":[id],"revision":revision,"path":"/api/send"})));
    }
    fn sample_project_prs_seen() -> Value {
        serde_json::json!({"thread":"0123456789abcdef".repeat(4),"generation":"fedcba9876543210".repeat(2),"version":1,"snapshot_id":"fedcba9876543210".repeat(4),"number":1,"action":"review","request_id":"01234567-89ab-cdef-0123-456789abcdef"})
    }
    fn sample_prompt_pr_action() -> Value {
        let mut payload = sample_project_prs_seen();
        payload.as_object_mut().unwrap().remove("thread");
        payload.as_object_mut().unwrap().remove("request_id");
        payload
    }
    #[test]
    fn prompt_pr_action_is_optional_but_incompatible_with_attachments() {
        assert!(valid_prompt_pr_action(None, false));
        assert!(valid_prompt_pr_action(None, true));
        let payload = sample_prompt_pr_action();
        assert!(valid_prompt_pr_action(Some(&payload), false));
        assert!(!valid_prompt_pr_action(Some(&payload), true));
    }
    #[test]
    fn prompt_pr_action_requires_exactly_five_fields() {
        let payload = sample_prompt_pr_action();
        for key in ["generation", "version", "snapshot_id", "number", "action"] {
            let mut invalid = payload.clone();
            invalid.as_object_mut().unwrap().remove(key);
            assert!(!valid_prompt_pr_action(Some(&invalid), false), "missing {}", key);
        }
        for key in ["thread", "request_id", "path", "url", "text", "attachments", "attachment_ids", "git"] {
            let mut invalid = payload.clone();
            invalid[key] = serde_json::json!("unexpected");
            assert!(!valid_prompt_pr_action(Some(&invalid), false), "extra {}", key);
            invalid.as_object_mut().unwrap().remove("snapshot_id");
            assert!(!valid_prompt_pr_action(Some(&invalid), false), "replacement {}", key);
        }
        for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(1), serde_json::json!("review"), serde_json::json!([]), serde_json::json!({})] {
            assert!(!valid_prompt_pr_action(Some(&invalid), false), "{:?}", invalid);
        }
    }
    #[test]
    fn project_pr_actions_accept_exact_ids_safe_versions_numbers_and_actions() {
        for digit in ["0", "f"] {
            for version in [1_u64, 2, 9_007_199_254_740_990, 9_007_199_254_740_991] {
                for number in [1_u64, 2, 9_999_999_999] {
                    for action in ["review", "rereview", "approve", "post", "show-comments", "address-comments", "commit-push", "request-rereview", "resolve-comments", "resolve-conflicts", "merge"] {
                        let payload = serde_json::json!({"generation":digit.repeat(32),"version":version,"snapshot_id":digit.repeat(64),"number":number,"action":action});
                        assert!(valid_prompt_pr_action(Some(&payload), false), "{:?}", payload);
                        let mut acknowledgment = payload;
                        acknowledgment["thread"] = serde_json::json!(digit.repeat(64));
                        acknowledgment["request_id"] = serde_json::json!("01234567-89ab-cdef-0123-456789abcdef");
                        assert!(valid_project_prs_seen(&acknowledgment), "{:?}", acknowledgment);
                    }
                }
            }
        }
        assert!(valid_project_prs_seen(&sample_project_prs_seen()));
        for path in ["/api/project-prs/action", "/api/project-prs/action?thread=abc", "/api/project-prs/action/", "/api/project-prs/../action", "/api/project-prs/seen", "/api/project-prs/seen?thread=abc", "/api/project-prs/seen/"] {
            assert!(route(path).is_err(), "{}", path);
        }
    }
    fn assert_invalid_pr_action(mut payload: Value) {
        assert!(!valid_project_prs_seen(&payload), "{:?}", payload);
        payload.as_object_mut().unwrap().remove("thread");
        payload.as_object_mut().unwrap().remove("request_id");
        assert!(!valid_prompt_pr_action(Some(&payload), false), "{:?}", payload);
    }
    #[test]
    fn project_prs_seen_rejects_malformed_identifiers_and_types() {
        for (key, length) in [("thread", 64), ("generation", 32), ("snapshot_id", 64)] {
            let id = "0123456789abcdef".repeat(length / 16);
            for invalid in [String::new(), "a".repeat(length - 1), "a".repeat(length + 1), id.to_ascii_uppercase(), format!("{}g", &id[..length - 1]), format!(" {}", &id[..length - 1]), format!("{}\n", &id[..length - 1]), format!("{}\u{00e9}", &id[..length - 2]), "../secret".into()] {
                let mut payload = sample_project_prs_seen();
                payload[key] = serde_json::json!(invalid);
                assert!(!valid_project_prs_seen(&payload), "{} {:?}", key, payload);
                if key != "thread" { assert_invalid_pr_action(payload); }
            }
            for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(false), serde_json::json!(1), serde_json::json!(1.0), serde_json::json!([]), serde_json::json!({})] {
                let mut payload = sample_project_prs_seen();
                payload[key] = invalid;
                assert!(!valid_project_prs_seen(&payload), "{} {:?}", key, payload);
                if key != "thread" { assert_invalid_pr_action(payload); }
            }
        }
    }
    #[test]
    fn project_pr_actions_require_strict_bounded_integer_version() {
        for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(false), serde_json::json!("1"), serde_json::json!([]), serde_json::json!({}), serde_json::json!(u64::MAX), serde_json::json!(i64::MIN)] {
            let mut payload = sample_project_prs_seen();
            payload["version"] = invalid;
            assert_invalid_pr_action(payload);
        }
        // Parse numeric wire forms too: integral floats/exponents must not be
        // coerced to integers, and oversized integers must never wrap or round in.
        for number in ["0", "-0", "-1", "1.0", "1.5", "1e0", "1E+0", "9007199254740991.0", "9007199254740992", "18446744073709551615", "18446744073709551616", "-18446744073709551617", "1e100"] {
            let mut payload = sample_project_prs_seen();
            payload["version"] = serde_json::from_str(number).unwrap();
            assert_invalid_pr_action(payload);
        }
    }
    #[test]
    fn project_pr_actions_require_strict_bounded_integer_number() {
        for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(false), serde_json::json!("1"), serde_json::json!([]), serde_json::json!({}), serde_json::json!(u64::MAX), serde_json::json!(i64::MIN)] {
            let mut payload = sample_project_prs_seen();
            payload["number"] = invalid;
            assert_invalid_pr_action(payload);
        }
        for number in ["0", "-0", "-1", "1.0", "1.5", "1e0", "1E+0", "9999999999.0", "10000000000", "9007199254740991", "18446744073709551616", "-18446744073709551617", "1e100"] {
            let mut payload = sample_project_prs_seen();
            payload["number"] = serde_json::from_str(number).unwrap();
            assert_invalid_pr_action(payload);
        }
    }
    #[test]
    fn resolve_conflicts_uses_the_same_prompt_and_receipt_metadata_guards() {
        let mut prompt = sample_prompt_pr_action();
        prompt["action"] = serde_json::json!("resolve-conflicts");
        assert!(valid_prompt_pr_action(Some(&prompt), false));
        assert!(!valid_prompt_pr_action(Some(&prompt), true));
        let mut receipt = sample_project_prs_seen();
        receipt["action"] = serde_json::json!("resolve-conflicts");
        assert!(valid_project_prs_seen(&receipt));
        for key in ["path", "base_ref", "head_sha", "base_sha", "command"] {
            let mut invalid_prompt = prompt.clone();
            invalid_prompt[key] = serde_json::json!("not an operation grant");
            assert!(!valid_prompt_pr_action(Some(&invalid_prompt), false));
            let mut invalid_receipt = receipt.clone();
            invalid_receipt[key] = serde_json::json!("not an operation grant");
            assert!(!valid_project_prs_seen(&invalid_receipt));
        }
    }
    #[test]
    fn merge_is_only_receipt_metadata_not_an_execution_payload() {
        let mut prompt = sample_prompt_pr_action();
        prompt["action"] = serde_json::json!("merge");
        assert!(valid_prompt_pr_action(Some(&prompt), false));
        assert!(!valid_prompt_pr_action(Some(&prompt), true));
        let mut receipt = sample_project_prs_seen();
        receipt["action"] = serde_json::json!("merge");
        assert!(valid_project_prs_seen(&receipt));
        for key in ["head_sha", "method", "admin", "auto_merge", "command"] {
            let mut invalid = prompt.clone();
            invalid[key] = serde_json::json!("not an operation grant");
            assert!(!valid_prompt_pr_action(Some(&invalid), false));
        }
    }
    #[test]
    fn project_pr_actions_reject_unknown_and_non_string_actions() {
        for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(false), serde_json::json!(1), serde_json::json!([]), serde_json::json!({})] {
            let mut payload = sample_project_prs_seen();
            payload["action"] = invalid;
            assert_invalid_pr_action(payload);
        }
        for action in ["", "Review", "REREVIEW", " review", "review ", "review\n", "show_comments", "address_comments", "commit", "push", "commit-push --force", "resolve_conflicts", "Resolve-conflicts", "resolve-conflicts ", "resolve-conflicts --all", "/pr review", "/api/send", "approve\u{00e9}"] {
            let mut payload = sample_project_prs_seen();
            payload["action"] = serde_json::json!(action);
            assert_invalid_pr_action(payload);
        }
    }
    #[test]
    fn project_prs_seen_requires_canonical_request_id() {
        let request_id = "01234567-89ab-cdef-0123-456789abcdef";
        for valid in [request_id, "00000000-0000-0000-0000-000000000000", "ffffffff-ffff-ffff-ffff-ffffffffffff"] {
            let mut payload = sample_project_prs_seen();
            payload["request_id"] = serde_json::json!(valid);
            assert!(valid_project_prs_seen(&payload));
        }
        for invalid in [String::new(), request_id[..35].into(), format!("{}0", request_id), request_id.to_ascii_uppercase(), request_id.replace('-', ""), format!("{{{}}}", request_id), format!("{}\n", &request_id[..35]), format!("{}\u{00e9}", &request_id[..34])] {
            let mut payload = sample_project_prs_seen();
            payload["request_id"] = serde_json::json!(invalid);
            assert!(!valid_project_prs_seen(&payload), "{:?}", payload);
        }
        for index in 0..request_id.len() {
            let mut invalid = request_id.to_owned();
            invalid.replace_range(index..index + 1, if [8, 13, 18, 23].contains(&index) { "a" } else { "-" });
            let mut payload = sample_project_prs_seen();
            payload["request_id"] = serde_json::json!(invalid);
            assert!(!valid_project_prs_seen(&payload), "{:?}", payload);
        }
        for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(false), serde_json::json!(1), serde_json::json!(1.0), serde_json::json!([]), serde_json::json!({})] {
            let mut payload = sample_project_prs_seen();
            payload["request_id"] = invalid;
            assert!(!valid_project_prs_seen(&payload), "{:?}", payload);
        }
    }
    #[test]
    fn project_prs_seen_requires_exactly_seven_fields() {
        let payload = sample_project_prs_seen();
        for key in ["thread", "generation", "version", "snapshot_id", "number", "action", "request_id"] {
            let mut invalid = payload.clone();
            invalid.as_object_mut().unwrap().remove(key);
            assert!(!valid_project_prs_seen(&invalid), "missing {}", key);
        }
        for key in ["path", "url", "text", "pr_action", "response_token", "visited", "git"] {
            let mut invalid = payload.clone();
            invalid[key] = serde_json::json!("/api/send");
            assert!(!valid_project_prs_seen(&invalid), "extra {}", key);
            invalid.as_object_mut().unwrap().remove("snapshot_id");
            assert!(!valid_project_prs_seen(&invalid), "replacement {}", key);
        }
        let mut old_payload = payload;
        for key in ["number", "action", "request_id"] { old_payload.as_object_mut().unwrap().remove(key); }
        assert!(!valid_project_prs_seen(&old_payload));
        for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(1), serde_json::json!("seen"), serde_json::json!([]), serde_json::json!({})] {
            assert!(!valid_project_prs_seen(&invalid), "{:?}", invalid);
        }
    }
    #[test]
    fn thread_activity_accepts_visit_read_and_combined_metadata() {
        for thread in ["0123456789abcdef".repeat(4), "0".repeat(64), "f".repeat(64)] {
            assert!(valid_thread_activity(&serde_json::json!({"thread":thread,"response_token":null,"visited":true})));
            for response_token in ["fedcba9876543210".repeat(4), "0".repeat(64), "f".repeat(64)] {
                for visited in [false, true] {
                    assert!(valid_thread_activity(&serde_json::json!({"thread":thread,"response_token":response_token,"visited":visited})));
                }
            }
        }
        assert!(route("/api/thread-activity").is_err());
    }
    #[test]
    fn thread_activity_rejects_malformed_ids_and_tokens() {
        let id = "0123456789abcdef".repeat(4);
        let payload = serde_json::json!({"thread":id,"response_token":id,"visited":true});
        for key in ["thread", "response_token"] {
            for invalid in [String::new(), "a".repeat(63), "a".repeat(65), id.to_ascii_uppercase(), format!("{}g", &id[..63]), format!(" {}", &id[..63]), format!("{}\n", &id[..63]), format!("{}\u{00e9}", &id[..62]), "../secret".into()] {
                let mut invalid_payload = payload.clone();
                invalid_payload[key] = serde_json::json!(invalid);
                assert!(!valid_thread_activity(&invalid_payload), "{} {:?}", key, invalid_payload);
            }
            for invalid in [serde_json::json!(true), serde_json::json!(false), serde_json::json!(1), serde_json::json!([]), serde_json::json!({})] {
                let mut invalid_payload = payload.clone();
                invalid_payload[key] = invalid;
                assert!(!valid_thread_activity(&invalid_payload), "{} {:?}", key, invalid_payload);
            }
        }
        assert!(!valid_thread_activity(&serde_json::json!({"thread":null,"response_token":id,"visited":true})));
    }
    #[test]
    fn thread_activity_requires_a_strict_boolean() {
        let id = "a".repeat(64);
        for visited in [serde_json::json!(null), serde_json::json!(0), serde_json::json!(1), serde_json::json!("true"), serde_json::json!("false"), serde_json::json!([]), serde_json::json!({})] {
            assert!(!valid_thread_activity(&serde_json::json!({"thread":id,"response_token":id,"visited":visited})));
        }
    }
    #[test]
    fn thread_activity_requires_exactly_three_fields() {
        let payload = serde_json::json!({"thread":"a".repeat(64),"response_token":null,"visited":true});
        for key in ["thread", "response_token", "visited"] {
            let mut invalid = payload.clone();
            invalid.as_object_mut().unwrap().remove(key);
            assert!(!valid_thread_activity(&invalid), "{}", key);
        }
        for key in ["path", "url", "text", "focus", "request_id", "git"] {
            let mut invalid = payload.clone();
            invalid[key] = serde_json::json!("/api/send");
            assert!(!valid_thread_activity(&invalid), "{}", key);
            invalid.as_object_mut().unwrap().remove("response_token");
            assert!(!valid_thread_activity(&invalid), "replacement {}", key);
        }
        for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(1), serde_json::json!("activity"), serde_json::json!([]), serde_json::json!({})] {
            assert!(!valid_thread_activity(&invalid), "{:?}", invalid);
        }
    }
    #[test]
    fn thread_activity_rejects_false_null_noop() {
        assert!(!valid_thread_activity(&serde_json::json!({"thread":"a".repeat(64),"response_token":null,"visited":false})));
    }
    fn sample_thread_name() -> Value {
        serde_json::json!({"thread":"0123456789abcdef".repeat(4),"mode":"pinned","title":"A thread name","revision":"fedcba9876543210".repeat(2)})
    }
    #[test]
    fn thread_name_accepts_pinned_and_auto_metadata() {
        for digit in ["0", "f"] {
            let mut payload = sample_thread_name();
            payload["thread"] = serde_json::json!(digit.repeat(64));
            payload["revision"] = serde_json::json!(digit.repeat(32));
            assert!(valid_thread_name(&payload));
            payload["mode"] = serde_json::json!("auto");
            payload["title"] = Value::Null;
            assert!(valid_thread_name(&payload));
        }
        for title in ["Name", "Two  internal spaces", "Quotes \" and backslash \\", "\u{00e9}\u{4e2d}\u{1f680}", "/rename stays metadata"] {
            let mut payload = sample_thread_name();
            payload["title"] = serde_json::json!(title);
            assert!(valid_thread_name(&payload), "{:?}", title);
        }
        for path in ["/api/thread-name", "/api/thread-name?thread=abc", "/api/thread-name/"] {
            assert!(route(path).is_err(), "{}", path);
        }
    }
    #[test]
    fn thread_name_requires_exactly_four_fields() {
        let payload = sample_thread_name();
        for key in ["thread", "mode", "title", "revision"] {
            let mut invalid = payload.clone();
            invalid.as_object_mut().unwrap().remove(key);
            assert!(!valid_thread_name(&invalid), "missing {}", key);
        }
        for key in ["path", "url", "text", "request_id", "name", "git"] {
            let mut invalid = payload.clone();
            invalid[key] = serde_json::json!("unexpected");
            assert!(!valid_thread_name(&invalid), "extra {}", key);
            invalid.as_object_mut().unwrap().remove("title");
            assert!(!valid_thread_name(&invalid), "replacement {}", key);
        }
        let mut automatic = payload;
        automatic["mode"] = serde_json::json!("auto");
        automatic.as_object_mut().unwrap().remove("title");
        assert!(!valid_thread_name(&automatic));
        for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(1), serde_json::json!("name"), serde_json::json!([]), serde_json::json!({})] {
            assert!(!valid_thread_name(&invalid), "{:?}", invalid);
        }
    }
    #[test]
    fn thread_name_requires_canonical_ids_and_strict_types() {
        for (key, length) in [("thread", 64), ("revision", 32)] {
            let id = "0123456789abcdef".repeat(length / 16);
            for invalid in [String::new(), "a".repeat(length - 1), "a".repeat(length + 1), id.to_ascii_uppercase(), format!("{}g", &id[..length - 1]), format!(" {}", &id[..length - 1]), format!("{}\n", &id[..length - 1]), format!("{}\u{00e9}", &id[..length - 2]), "../secret".into()] {
                let mut payload = sample_thread_name();
                payload[key] = serde_json::json!(invalid);
                assert!(!valid_thread_name(&payload), "{} {:?}", key, payload);
            }
        }
        for key in ["thread", "mode", "title", "revision"] {
            for invalid in [serde_json::json!(null), serde_json::json!(true), serde_json::json!(false), serde_json::json!(1), serde_json::json!(1.0), serde_json::json!([]), serde_json::json!({})] {
                let mut payload = sample_thread_name();
                payload[key] = invalid;
                assert!(!valid_thread_name(&payload), "{} {:?}", key, payload);
            }
        }
    }
    #[test]
    fn thread_name_requires_exact_modes_and_auto_null_title() {
        for mode in ["", "Auto", "PINNED", " auto", "auto ", "pinned\n", "rename", "/rename"] {
            let mut payload = sample_thread_name();
            payload["mode"] = serde_json::json!(mode);
            assert!(!valid_thread_name(&payload), "{:?}", mode);
        }
        for title in [serde_json::json!("Name"), serde_json::json!(""), serde_json::json!(true), serde_json::json!(1), serde_json::json!([]), serde_json::json!({})] {
            let mut payload = sample_thread_name();
            payload["mode"] = serde_json::json!("auto");
            payload["title"] = title;
            assert!(!valid_thread_name(&payload), "{:?}", payload);
        }
    }
    #[test]
    fn thread_name_title_is_trimmed_and_bounded_in_utf8_bytes() {
        for title in ["x".repeat(120), "\u{00e9}".repeat(60), "\u{4e2d}".repeat(40), "\u{1f680}".repeat(30), "\\".repeat(120), "\"".repeat(120)] {
            let mut payload = sample_thread_name();
            payload["title"] = serde_json::json!(title);
            assert!(valid_thread_name(&payload));
            assert!(serde_json::to_vec(&payload).unwrap().len() <= 1024);
        }
        for title in [String::new(), " ".into(), " leading".into(), "trailing ".into(), "\u{00a0}Name".into(), "Name\u{2000}".into(), "x".repeat(121), "\u{00e9}".repeat(61), "\u{4e2d}".repeat(41), "\u{1f680}".repeat(31), "x".repeat(1024)] {
            let mut payload = sample_thread_name();
            payload["title"] = serde_json::json!(title);
            assert!(!valid_thread_name(&payload), "{:?}", payload);
        }
        let mut oversized = sample_thread_name();
        oversized["title"] = serde_json::json!("x".repeat(1024));
        assert!(serde_json::to_vec(&oversized).unwrap().len() > 1024);
        assert!(!valid_thread_name(&oversized));
    }
    #[test]
    fn thread_name_rejects_controls_and_basic_hidden_format_characters() {
        let hidden = [0x00ad, 0x061c, 0x180e, 0xfeff]
            .into_iter().chain(0x200b..=0x200f).chain(0x2028..=0x202e)
            .chain(0x2060..=0x206f).chain(0xfff9..=0xfffb).chain(0xe0000..=0xe007f);
        for code in (0..=31).chain(127..=159).chain(hidden) {
            let mut payload = sample_thread_name();
            payload["title"] = serde_json::json!(format!("Name{}hidden", char::from_u32(code).unwrap()));
            assert!(!valid_thread_name(&payload), "U+{:04X}", code);
        }
    }
    #[test]
    fn music_read_route_is_exact_and_optional() {
        assert!(route("/api/music").is_ok());
        for path in ["/api/music?", "/api/music?path=x", "/api/music/", "/api/music/settings", "/api/music/upload", "/api/music/audio/00000000-0000-0000-0000-000000000000", "/api/music/../threads", "http://example.com/api/music", "/api/music\n"] {
            assert!(route(path).is_err(), "{:?}", path);
        }
        assert!(optional_read_error("/api/music", "Harken server returned HTTP 404 while requesting /api/music."));
        assert!(optional_read_error("/api/music", "Harken server returned HTTP 503 while requesting /api/music."));
        assert!(!optional_read_error("/api/music", "Harken server rejected the token."));
        assert!(!optional_read_error("/api/music", "Harken server unavailable."));
        assert!(!optional_read_error("/api/music?path=x", "Harken server returned HTTP 404."));
    }
    #[test]
    fn music_settings_are_exact_json_with_a_byte_limit() {
        let payload = serde_json::json!({"enabled":true,"volume":0.25,"selected_id":null});
        assert_eq!(music_settings_body(&payload).unwrap(), serde_json::to_vec(&payload).unwrap());
        let limit = serde_json::json!("x".repeat(MAX_MUSIC_SETTINGS - 2));
        assert_eq!(music_settings_body(&limit).unwrap().len(), MAX_MUSIC_SETTINGS);
        assert!(music_settings_body(&serde_json::json!("x".repeat(MAX_MUSIC_SETTINGS - 1))).is_err());
        assert!(music_settings_body(&serde_json::json!("\u{00e9}".repeat(MAX_MUSIC_SETTINGS / 2))).is_err());
    }
    #[test]
    fn music_uuids_and_mime_types_are_canonical() {
        for id in ["01234567-89ab-cdef-0123-456789abcdef", "00000000-0000-0000-0000-000000000000"] {
            assert!(valid_music_uuid(id));
        }
        for id in ["", "01234567-89AB-cdef-0123-456789abcdef", "0123456789abcdef0123456789abcdef", "g1234567-89ab-cdef-0123-456789abcdef", "01234567_89ab-cdef-0123-456789abcdef", "../00000-0000-0000-0000-000000000000"] {
            assert!(!valid_music_uuid(id));
        }
        for mime in ["audio/mpeg", "audio/mp4", "audio/aac", "audio/wav", "audio/ogg", "audio/flac"] { assert!(valid_music_mime(mime)); }
        for mime in ["", "audio/webm", "audio/mp3", "audio/x-wav", "audio/MPEG", "text/html", "audio/mpeg; charset=utf-8", "audio/ogg\n"] { assert!(!valid_music_mime(mime)); }
    }
    fn sample_music_upload() -> Value {
        serde_json::json!({"upload_id":"00000000-0000-0000-0000-000000000000", "name":"A + &?#%.mp3", "mime":"audio/mpeg", "data_base64":"AAEC/w=="})
    }
    #[test]
    fn music_upload_sends_exact_decoded_bytes_and_encoded_metadata() {
        let payload = sample_music_upload();
        let (path, body) = music_upload_body(&payload).unwrap();
        assert_eq!(body, vec![0, 1, 2, 255]);
        let query = path.strip_prefix("/api/music/upload?").unwrap();
        let fields: Vec<_> = url::form_urlencoded::parse(query.as_bytes()).collect();
        assert_eq!(fields.len(), 3);
        assert_eq!(fields[0].0, "upload_id");
        assert_eq!(fields[0].1, payload["upload_id"].as_str().unwrap());
        assert_eq!(fields[1].0, "name");
        assert_eq!(fields[1].1, payload["name"].as_str().unwrap());
        assert_eq!(fields[2].0, "mime");
        assert_eq!(fields[2].1, "audio/mpeg");
        assert!(!query.contains('#'));
    }
    #[test]
    fn music_upload_rejects_unbounded_or_path_metadata() {
        let mut payload = sample_music_upload();
        for name in [String::new(), " ".into(), "../track.mp3".into(), "folder\\track.mp3".into(), "track\n.mp3".into(), "track\u{0085}.mp3".into(), "x".repeat(513), "\u{00e9}".repeat(257)] {
            payload["name"] = serde_json::json!(name);
            assert!(music_upload_body(&payload).is_err());
        }
        for name in ["x".repeat(512), "\u{00e9}".repeat(256)] {
            payload["name"] = serde_json::json!(name);
            assert!(music_upload_body(&payload).is_ok());
        }
        for (key, value) in [("upload_id", serde_json::json!("00000000-0000-0000-0000-00000000000G")), ("mime", serde_json::json!("text/html")), ("name", serde_json::json!(null)), ("data_base64", serde_json::json!(42))] {
            let mut invalid = sample_music_upload();
            invalid[key] = value;
            assert!(music_upload_body(&invalid).is_err());
        }
        let mut invalid = sample_music_upload();
        invalid["path"] = serde_json::json!("/api/send");
        assert!(music_upload_body(&invalid).is_err());
        invalid.as_object_mut().unwrap().remove("path");
        invalid.as_object_mut().unwrap().remove("mime");
        assert!(music_upload_body(&invalid).is_err());
        assert!(music_upload_body(&serde_json::json!([])).is_err());
    }
    #[test]
    fn music_base64_has_encoded_and_decoded_limits() {
        assert_eq!(music_base64_size(4, 2), Some(1));
        assert_eq!(music_base64_size(4, 1), Some(2));
        assert_eq!(music_base64_size(4, 0), Some(3));
        assert_eq!(music_base64_size(MAX_MUSIC_BASE64, 2), Some(MAX_MUSIC_BYTES));
        assert_eq!(music_base64_size(MAX_MUSIC_BASE64, 1), None);
        assert_eq!(music_base64_size(MAX_MUSIC_BASE64, 0), None);
        for (size, padding) in [(0, 0), (3, 0), (4, 3), (MAX_MUSIC_BASE64 + 4, 2), (usize::MAX, 0)] {
            assert_eq!(music_base64_size(size, padding), None);
        }
        for encoded in ["", "AA", "AA===", "AA-_", "AA==\n", " AA==", "!!!!", "AB=="] {
            let mut invalid = sample_music_upload();
            invalid["data_base64"] = serde_json::json!(encoded);
            assert!(music_upload_body(&invalid).is_err(), "{:?}", encoded);
        }
    }
    #[test]
    fn music_audio_requests_are_fixed_and_bounded() {
        let id = "00000000-0000-0000-0000-000000000000";
        assert_eq!(music_audio_end(id, 0, 1).unwrap(), 0);
        assert_eq!(music_audio_end(id, 17, MAX_MUSIC_CHUNK as u64).unwrap(), 17 + MAX_MUSIC_CHUNK as u64 - 1);
        assert!(music_audio_end(id, MAX_MUSIC_BYTES as u64, 1).is_ok());
        for (offset, length) in [(0, 0), (0, MAX_MUSIC_CHUNK as u64 + 1), (MAX_MUSIC_BYTES as u64 + 1, 1), (u64::MAX, 1), (1, u64::MAX)] {
            assert!(music_audio_end(id, offset, length).is_err());
        }
        assert!(music_audio_end("../track", 0, 1).is_err());
    }
    #[test]
    fn music_audio_headers_require_small_matching_ranges() {
        assert_eq!(music_audio_response_size(200, "audio/mpeg", Some("4"), None, 0, 4).unwrap(), Some(4));
        assert_eq!(music_audio_response_size(200, "audio/mpeg", None, None, 0, 4).unwrap(), None);
        assert_eq!(music_audio_response_size(206, "audio/ogg", Some("4"), Some("bytes 10-13/100"), 10, 4).unwrap(), Some(4));
        assert_eq!(music_audio_response_size(206, "audio/flac", None, Some("bytes 98-99/100"), 98, 4).unwrap(), Some(2));
        let last = MAX_MUSIC_BYTES as u64 - 1;
        assert_eq!(music_audio_response_size(206, "audio/wav", Some("1"), Some(&format!("bytes {}-{}/{}", last, last, MAX_MUSIC_BYTES)), last, 1).unwrap(), Some(1));
        for (status, mime, size, range, offset, length) in [
            (201, "audio/mpeg", Some("4"), None, 0, 4),
            (200, "audio/mpeg", Some("4"), None, 1, 4),
            (200, "audio/mpeg", Some("5"), None, 0, 4),
            (200, "text/html", Some("4"), None, 0, 4),
            (200, "audio/mpeg", Some("+4"), None, 0, 4),
            (200, "audio/mpeg", Some("18446744073709551616"), None, 0, 4),
            (200, "audio/mpeg", Some("4"), Some("bytes 0-3/4"), 0, 4),
            (206, "audio/mpeg", Some("4"), None, 10, 4),
            (206, "audio/mpeg", Some("3"), Some("bytes 10-13/100"), 10, 4),
            (206, "audio/mpeg", None, Some("bytes 11-13/100"), 10, 4),
            (206, "audio/mpeg", None, Some("bytes 10-14/100"), 10, 4),
            (206, "audio/mpeg", None, Some("bytes 10-9/100"), 10, 4),
            (206, "audio/mpeg", None, Some("bytes 10-13/13"), 10, 4),
            (206, "audio/mpeg", None, Some("bytes 10-13/268435457"), 10, 4),
            (206, "audio/mpeg", None, Some("bytes 10-13/*"), 10, 4),
            (206, "audio/mpeg", None, Some("bytes +10-13/100"), 10, 4),
            (206, "audio/mpeg", None, Some("bytes 10-13/100/100"), 10, 4),
            (206, "audio/mpeg", None, Some("items 10-13/100"), 10, 4),
            (206, "audio/mpeg", None, Some("bytes 10-13/100, 20-23/100"), 10, 4),
        ] {
            assert!(music_audio_response_size(status, mime, size, range, offset, length).is_err(), "{} {:?}", status, range);
        }
    }
    #[test]
    fn only_read_routes() {
        assert!(route("/api/threads").is_ok());
        assert!(route("/api/messages?thread=abc%2Fdef").is_ok());
        assert!(route(&format!("/api/messages?thread=abc&revision={}", "a".repeat(64))).is_ok());
        assert!(route("/api/messages?thread=abc&revision=bad").is_err());
        assert!(route(&format!("/api/messages?thread=abc&revision={}&revision={}", "a".repeat(64), "b".repeat(64))).is_err());
        for path in [
            "http://evil/api/threads",
            "/api/send",
            "/api/queue",
            "/api/queue?thread=abc",
            "/api/messages?thread=a&other=b",
            "/api/threads/../send",
        ] {
            assert!(route(path).is_err());
        }
    }
}
