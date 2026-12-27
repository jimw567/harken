//! Desktop pairing and the two fixed OpenSSH operations. Neither takes the
//! Harken credential as a command argument or reads it from the remote host.
use std::{
    io::Read,
    process::{Command, Stdio},
    time::{Duration, Instant},
};

const INVALID: &str = "Enter the Harken server token or desktop pairing code, not a URL.";
const LOOKUP_FAILED: &str =
    "Cannot verify the SSH account. Check SSH access or use the desktop code from --show-token.";

fn uid(text: &str) -> Option<u32> {
    let value = text.parse::<u32>().ok()?;
    (value != u32::MAX && value.to_string() == text).then_some(value)
}

pub(super) fn pairing(code: &str) -> Result<(Option<u32>, String), String> {
    let (id, token) = match code.split_once(':') {
        Some((id, token)) => (Some(uid(id).ok_or(INVALID)?), token),
        None => (None, code),
    };
    if token.len() != 43
        || !token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    {
        return Err(INVALID.into());
    }
    Ok((id, token.to_owned()))
}

fn ssh() -> Result<Command, String> {
    #[cfg(windows)]
    let executable = {
        // Do not search the current directory or PATH for ssh.exe.
        let root = std::env::var_os("SystemRoot").ok_or("SystemRoot is unavailable.")?;
        std::path::PathBuf::from(root).join("System32/OpenSSH/ssh.exe")
    };
    #[cfg(not(windows))]
    let executable = std::path::PathBuf::from("/usr/bin/ssh");
    let mut command = Command::new(executable);
    // Ignore SSH config to exclude configured commands and additional forwards.
    // Default known_hosts and default keys/ssh-agent are still used.
    command.args([
        "-T",
        "-a",
        "-x",
        "-F",
        "none",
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
    command.stdin(Stdio::null()).stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    Ok(command)
}

fn lookup_command(target: &str) -> Result<Command, String> {
    let mut command = ssh()?;
    command
        .args(["-o", "ClearAllForwardings=yes", target, "/usr/bin/id -u"])
        .stdout(Stdio::piped());
    Ok(command)
}

pub(super) fn discover_uid(target: &str) -> Result<u32, String> {
    read_uid(lookup_command(target)?, Duration::from_secs(12))
}

fn read_uid(mut command: Command, timeout: Duration) -> Result<u32, String> {
    let mut child = command.spawn().map_err(|_| LOOKUP_FAILED)?;
    let deadline = Instant::now() + timeout;
    // A valid response fits in the pipe. Never accumulate arbitrary SSH output;
    // a noisy or stalled session that fills the pipe is killed at the deadline.
    loop {
        match child.try_wait() {
            Ok(Some(status)) if status.success() => break,
            Ok(Some(_)) => return Err(LOOKUP_FAILED.into()),
            Ok(None) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(25)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(LOOKUP_FAILED.into());
            }
        }
    }
    let mut output = String::new();
    child
        .stdout
        .take()
        .ok_or(LOOKUP_FAILED)?
        .take(12)
        .read_to_string(&mut output)
        .map_err(|_| LOOKUP_FAILED)?;
    // Exactly one canonical decimal UID (at most ten digits) and LF. A banner,
    // multiple lines or a truncated prefix must never select a socket.
    output
        .strip_suffix('\n')
        .and_then(uid)
        .ok_or_else(|| LOOKUP_FAILED.into())
}

pub(super) fn tunnel(target: &str, port: u16, uid: u32) -> Result<Command, String> {
    let mut command = ssh()?;
    command
        .args(["-N", "-L"])
        .arg(format!("127.0.0.1:{port}:/run/user/{uid}/harken-4317.sock"))
        .arg(target)
        .stdout(Stdio::null());
    Ok(command)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bare_token_requests_discovery_and_desktop_code_pins_uid() {
        let secret = format!("_-{}", "a".repeat(41));
        assert_eq!(pairing(&secret).unwrap(), (None, secret.clone()));
        assert_eq!(
            pairing(&format!("1234:{secret}")).unwrap(),
            (Some(1234), secret.clone())
        );
        for bad in [
            "",
            "+1",
            "01",
            "-2",
            "../1",
            "1:2",
            "1/",
            "4294967295",
            "4294967296",
        ] {
            assert!(pairing(&format!("{bad}:{secret}")).is_err());
        }
        for bad in [
            "short",
            "1:short",
            &format!("1:{}!", &secret[1..]),
            &format!("{secret} "),
            &format!("{secret}x"),
            &format!("https://example.org/#token={secret}"),
        ] {
            assert_eq!(pairing(bad).unwrap_err(), INVALID);
        }
    }

    #[test]
    fn ssh_operations_share_strict_options_and_distinct_destinations() {
        let target = "user@host.example";
        for (cmd, lookup) in [
            (lookup_command(target).unwrap(), true),
            (tunnel(target, 55555, 1234).unwrap(), false),
        ] {
            let args: Vec<_> = cmd.get_args().map(|a| a.to_str().unwrap()).collect();
            assert!(args.windows(2).any(|a| a == ["-F", "none"]));
            for option in [
                "BatchMode=yes",
                "StrictHostKeyChecking=yes",
                "ForwardAgent=no",
                "PermitLocalCommand=no",
                "ControlPath=none",
                "ExitOnForwardFailure=yes",
            ] {
                assert!(args.windows(2).any(|a| a == ["-o", option]));
            }
            if lookup {
                assert!(args.ends_with(&[
                    "-o",
                    "ClearAllForwardings=yes",
                    target,
                    "/usr/bin/id -u"
                ]));
                assert!(!args.contains(&"-L") && !args.contains(&"-N"));
            } else {
                assert!(args.ends_with(&[
                    "-N",
                    "-L",
                    "127.0.0.1:55555:/run/user/1234/harken-4317.sock",
                    target
                ]));
            }
        }
    }

    #[cfg(unix)]
    #[test]
    fn uid_requires_success_and_one_complete_line() {
        for (input, expected) in [
            ("1234\n", Some(1234)),
            ("0\n", Some(0)),
            ("4294967294\n", Some(4294967294)),
            ("", None),
            (" 1234\n", None),
            ("1234", None),
            ("+1\n", None),
            ("01\n", None),
            ("4294967295\n", None),
            ("4294967296\n", None),
            ("notice\n1234\n", None),
            ("1234\n0\n", None),
            ("1234\n\n", None),
            ("1/../2\n", None),
            ("4294967294\nx", None),
        ] {
            let mut cmd = Command::new("/usr/bin/printf");
            cmd.args(["%s", input]).stdout(Stdio::piped());
            assert_eq!(read_uid(cmd, Duration::from_secs(3)).ok(), expected);
        }
        for script in ["echo 1234; exit 1", "exec sleep 10", "exec yes 1234"] {
            let mut cmd = Command::new("/bin/sh");
            cmd.args(["-c", script]).stdout(Stdio::piped());
            let start = Instant::now();
            assert_eq!(
                read_uid(cmd, Duration::from_millis(250)).unwrap_err(),
                LOOKUP_FAILED
            );
            assert!(start.elapsed() < Duration::from_secs(5));
        }
    }
}
