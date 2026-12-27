//! Exercise the native session through real HTTP reads. Only SSH lookup and
//! forwarding are synthetic. No SSH executable, keys or running server needed.
use super::*;
use std::{
    io::{BufRead, BufReader, Read, Write},
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex as Log,
    },
    thread,
};

const FIRST: &str = "first@host.example";
const SECOND: &str = "second@host.example";
const RESTRICTED: &str = "restricted@host.example";

#[derive(Debug, PartialEq)]
enum Event {
    Lookup(String),
    Forward(String, u32),
    Health(u32, bool),
    Threads(u32),
    Stop(u32),
}
use Event::*;

#[derive(Default)]
struct Fixture {
    session: Session<Forwarder>,
    events: Arc<Log<Vec<Event>>>,
    drop_read: Arc<AtomicBool>,
}

struct Forwarder {
    done: Arc<AtomicBool>,
    worker: thread::JoinHandle<()>,
}

impl Tunnel for Forwarder {
    fn exited(&mut self) -> Result<bool, String> {
        Ok(self.worker.is_finished())
    }

    fn stop(self) {
        self.done.store(true, Ordering::Release);
        self.worker.join().expect("fixture server failed");
    }
}

impl Ssh for Fixture {
    type Process = Forwarder;

    async fn discover_uid(&self, target: &str) -> Result<u32, String> {
        self.events.lock().unwrap().push(Lookup(target.into()));
        match target {
            FIRST => Ok(1001),
            SECOND => Ok(1002),
            _ => Err("Lookup denied".into()),
        }
    }

    fn forward(&self, target: &str, uid: u32) -> Result<(u16, Forwarder), String> {
        self.events
            .lock()
            .unwrap()
            .push(Forward(target.into(), uid));
        let secret = match (target, uid) {
            (FIRST, 1001) => "a",
            (SECOND, 1002) => "b",
            (RESTRICTED, 1003) => "c",
            _ => return Err("Unexpected forwarding destination".into()),
        };
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        listener.set_nonblocking(true).unwrap();
        let port = listener.local_addr().unwrap().port();
        let events = self.events.clone();
        let drop_read = self.drop_read.clone();
        let done = Arc::new(AtomicBool::new(false));
        let stopping = done.clone();
        let worker = thread::spawn(move || {
            while !stopping.load(Ordering::Acquire) {
                let mut stream = match listener.accept() {
                    Ok((stream, _)) => stream,
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                        thread::sleep(Duration::from_millis(2));
                        continue;
                    }
                    Err(_) => break,
                };
                stream.set_nonblocking(false).unwrap();
                stream
                    .set_read_timeout(Some(Duration::from_secs(2)))
                    .unwrap();
                stream
                    .set_write_timeout(Some(Duration::from_secs(2)))
                    .unwrap();
                let mut lines = BufReader::new((&stream).take(8192)).lines();
                let Some(Ok(request)) = lines.next() else {
                    continue;
                };
                let mut authorized = false;
                for line in lines.map_while(Result::ok).take_while(|s| !s.is_empty()) {
                    if let Some((key, value)) = line.split_once(':') {
                        if key.eq_ignore_ascii_case("authorization") {
                            authorized = value.trim() == format!("Bearer {}", secret.repeat(43));
                        }
                    }
                }
                let health = request == "GET /api/health HTTP/1.1";
                if health {
                    events.lock().unwrap().push(Health(uid, authorized));
                }
                let (status, body) = if !authorized {
                    ("401 Unauthorized", Value::Null)
                } else if health {
                    (
                        "200 OK",
                        serde_json::json!({"status":"ok", "mode":"coordinated",
                        "server_version":env!("CARGO_PKG_VERSION"), "protocol_version":PROTOCOL_VERSION}),
                    )
                } else if request == "GET /api/threads HTTP/1.1" {
                    events.lock().unwrap().push(Threads(uid));
                    if drop_read.swap(false, Ordering::AcqRel) {
                        continue; // Close before sending a response, like a lost tunnel.
                    }
                    (
                        "200 OK",
                        serde_json::json!({"threads":[{"title":format!("account-{uid}")}]}),
                    )
                } else {
                    ("404 Not Found", Value::Null)
                };
                let body = body.to_string();
                let _ = write!(
                    stream,
                    "HTTP/1.1 {status}\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{body}",
                    body.len()
                );
            }
            events.lock().unwrap().push(Stop(uid));
        });
        Ok((port, Forwarder { done, worker }))
    }
}

impl Fixture {
    async fn connect(&self, target: &str, code: String) -> Result<(), String> {
        pair(&self.session, self, target.into(), code).await
    }

    async fn threads(&self) -> Result<Value, String> {
        read_session(&self.session, self, "/api/threads".into()).await
    }

    async fn disconnected(&self) {
        assert_eq!(
            self.threads().await.unwrap_err(),
            "Connect to an existing Harken server first."
        );
    }

    fn expect(&self, events: &[Event]) {
        let actual = std::mem::take(&mut *self.events.lock().unwrap());
        assert_eq!(actual, events);
    }
}

#[test]
fn bare_token_discovers_once_and_authenticates() {
    tauri::async_runtime::block_on(async {
        let f = Fixture::default();
        f.connect(FIRST, "a".repeat(43)).await.unwrap();
        assert_eq!(
            f.threads().await.unwrap()["threads"][0]["title"],
            "account-1001"
        );
        f.expect(&[
            Lookup(FIRST.into()),
            Forward(FIRST.into(), 1001),
            Health(1001, true),
            Threads(1001),
        ]);
    });
}

#[test]
fn explicit_code_never_runs_a_remote_command() {
    tauri::async_runtime::block_on(async {
        let f = Fixture::default();
        f.connect(RESTRICTED, format!("1003:{}", "c".repeat(43)))
            .await
            .unwrap();
        assert_eq!(
            f.threads().await.unwrap()["threads"][0]["title"],
            "account-1003"
        );
        f.expect(&[
            Forward(RESTRICTED.into(), 1003),
            Health(1003, true),
            Threads(1003),
        ]);
    });
}

#[test]
fn failed_lookup_drops_previous_account_before_discovery() {
    tauri::async_runtime::block_on(async {
        let f = Fixture::default();
        f.connect(FIRST, "a".repeat(43)).await.unwrap();
        assert_eq!(
            f.connect(RESTRICTED, "c".repeat(43)).await.unwrap_err(),
            "Lookup denied"
        );
        f.disconnected().await;
        f.expect(&[
            Lookup(FIRST.into()),
            Forward(FIRST.into(), 1001),
            Health(1001, true),
            Stop(1001),
            Lookup(RESTRICTED.into()),
        ]);
    });
}

#[test]
fn rejected_token_after_lookup_leaves_no_tunnel() {
    tauri::async_runtime::block_on(async {
        let f = Fixture::default();
        assert_eq!(
            f.connect(FIRST, "x".repeat(43)).await.unwrap_err(),
            "Harken server rejected the token."
        );
        f.disconnected().await;
        f.expect(&[
            Lookup(FIRST.into()),
            Forward(FIRST.into(), 1001),
            Health(1001, false),
            Stop(1001),
        ]);
    });
}

#[test]
fn recovery_reauthenticates_without_rediscovering_uid() {
    tauri::async_runtime::block_on(async {
        let f = Fixture::default();
        f.connect(FIRST, "a".repeat(43)).await.unwrap();
        f.drop_read.store(true, Ordering::Release);
        assert_eq!(f.threads().await.unwrap_err(), "Harken server unavailable.");
        assert_eq!(
            f.threads().await.unwrap_err(),
            "Disconnected. Waiting to retry."
        );
        f.expect(&[
            Lookup(FIRST.into()),
            Forward(FIRST.into(), 1001),
            Health(1001, true),
            Threads(1001),
            Stop(1001),
        ]);
        // Advance only this session's retry deadline, not the process clock.
        f.session.lock().await.as_mut().unwrap().retry_after = Instant::now();
        assert_eq!(
            f.threads().await.unwrap()["threads"][0]["title"],
            "account-1001"
        );
        f.expect(&[
            Forward(FIRST.into(), 1001),
            Health(1001, true),
            Threads(1001),
        ]);
    });
}

#[test]
fn disconnect_then_pair_to_a_different_account() {
    tauri::async_runtime::block_on(async {
        let f = Fixture::default();
        f.connect(FIRST, "a".repeat(43)).await.unwrap();
        unpair(&f.session).await;
        f.disconnected().await;
        f.connect(SECOND, "b".repeat(43)).await.unwrap();
        assert_eq!(
            f.threads().await.unwrap()["threads"][0]["title"],
            "account-1002"
        );
        f.expect(&[
            Lookup(FIRST.into()),
            Forward(FIRST.into(), 1001),
            Health(1001, true),
            Stop(1001),
            Lookup(SECOND.into()),
            Forward(SECOND.into(), 1002),
            Health(1002, true),
            Threads(1002),
        ]);
    });
}
