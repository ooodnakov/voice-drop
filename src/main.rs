#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::ffi::{OsStr, OsString};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Component, Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};
use tauri::Emitter;

const SEND_SCRIPT: &str = include_str!("../tg_send.py");

const THEMES: [&str; 5] = ["system", "gruvbox-dark", "gruvbox-light", "paper", "slate"];
const MAX_CAPTURE_BYTES: usize = 64 * 1024;
const PROBE_TIMEOUT: Duration = Duration::from_secs(20);
const INSTALL_TIMEOUT: Duration = Duration::from_secs(300);

static UNIQUE_COUNTER: AtomicU64 = AtomicU64::new(1);

fn next_unique_id() -> u64 {
    UNIQUE_COUNTER.fetch_add(1, Ordering::Relaxed)
}

fn app_dir() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|path| path.parent().map(Path::to_path_buf))
        .unwrap_or_else(|| PathBuf::from("."))
}

fn create_private_new(path: &Path) -> std::io::Result<std::fs::File> {
    let mut options = std::fs::OpenOptions::new();
    options.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    options.open(path)
}

fn open_lock_file(path: &Path) -> std::io::Result<std::fs::File> {
    let mut options = std::fs::OpenOptions::new();
    options.create(true).read(true).write(true).truncate(false);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    options.open(path)
}

fn is_writable(dir: &Path) -> bool {
    let probe = dir.join(format!(
        ".voicedrop-write-test-{}-{}",
        std::process::id(),
        next_unique_id()
    ));
    match create_private_new(&probe) {
        Ok(file) => {
            drop(file);
            let _ = std::fs::remove_file(&probe);
            true
        }
        Err(_) => false,
    }
}

fn is_macos_bundle_macos_dir(dir: &Path) -> bool {
    let mut comps = dir.components().rev();
    let Some(last) = comps.next() else {
        return false;
    };
    let Some(parent) = comps.next() else {
        return false;
    };
    let Some(bundle) = comps.next() else {
        return false;
    };
    last.as_os_str().eq_ignore_ascii_case("MacOS")
        && parent.as_os_str().eq_ignore_ascii_case("Contents")
        && Path::new(bundle.as_os_str())
            .extension()
            .is_some_and(|ext| ext.eq_ignore_ascii_case("app"))
}

fn has_portable_marker(dir: &Path) -> bool {
    dir.join(".portable").is_file()
        || dir.join("portable.txt").is_file()
        || dir.join("data").join("config.json").is_file()
}

fn strip_windows_verbatim_prefix(path: &Path) -> PathBuf {
    let s = path.to_string_lossy();
    if let Some(stripped) = s.strip_prefix(r"\\?\") {
        PathBuf::from(stripped)
    } else {
        path.to_path_buf()
    }
}

fn path_starts_with_ignore_ascii_case(path: &Path, prefix: &Path) -> bool {
    let norm_path = strip_windows_verbatim_prefix(path);
    let norm_prefix = strip_windows_verbatim_prefix(prefix);
    let mut p_comps = norm_path.components();
    let mut saw_prefix = false;
    for pre in norm_prefix.components() {
        saw_prefix = true;
        let Some(p) = p_comps.next() else {
            return false;
        };
        if !p.as_os_str().eq_ignore_ascii_case(pre.as_os_str()) {
            return false;
        }
    }
    saw_prefix
}

fn is_windows_installer_dir(dir: &Path, installer_roots: &[PathBuf]) -> bool {
    installer_roots
        .iter()
        .filter(|root| !root.as_os_str().is_empty())
        .any(|root| path_starts_with_ignore_ascii_case(dir, root))
}

#[cfg(windows)]
fn windows_installer_roots() -> Vec<PathBuf> {
    let mut roots = Vec::new();
    for key in ["ProgramFiles", "ProgramFiles(x86)"] {
        if let Some(value) = non_empty_env_path(key) {
            roots.push(value);
        }
    }
    if let Some(local) = non_empty_env_path("LOCALAPPDATA") {
        roots.push(local.join("Programs"));
    }
    roots
}

fn non_empty_env_path(key: &str) -> Option<PathBuf> {
    std::env::var_os(key)
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
}

#[cfg(any(windows, test))]
fn resolve_user_data_dir_windows(
    appdata: Option<PathBuf>,
    local_appdata: Option<PathBuf>,
    userprofile: Option<PathBuf>,
    homedrive_homepath: Option<PathBuf>,
    fallback_app_dir: PathBuf,
) -> PathBuf {
    if let Some(dir) = appdata.filter(|d| !d.as_os_str().is_empty()) {
        return dir.join("VoiceDrop");
    }
    if let Some(dir) = local_appdata.filter(|d| !d.as_os_str().is_empty()) {
        return dir.join("VoiceDrop");
    }
    if let Some(dir) = userprofile.filter(|d| !d.as_os_str().is_empty()) {
        return dir.join("AppData").join("Roaming").join("VoiceDrop");
    }
    if let Some(dir) = homedrive_homepath.filter(|d| !d.as_os_str().is_empty()) {
        return dir.join("AppData").join("Roaming").join("VoiceDrop");
    }
    fallback_app_dir
}

fn user_data_dir() -> PathBuf {
    #[cfg(windows)]
    {
        let homedrive_homepath = match (
            std::env::var_os("HOMEDRIVE").filter(|v| !v.is_empty()),
            std::env::var_os("HOMEPATH").filter(|v| !v.is_empty()),
        ) {
            (Some(mut drive), Some(path)) => {
                drive.push(path);
                Some(PathBuf::from(drive))
            }
            _ => None,
        };
        resolve_user_data_dir_windows(
            non_empty_env_path("APPDATA"),
            non_empty_env_path("LOCALAPPDATA"),
            non_empty_env_path("USERPROFILE"),
            homedrive_homepath,
            app_dir(),
        )
    }
    #[cfg(target_os = "macos")]
    {
        if let Some(home) = non_empty_env_path("HOME").filter(|p| p.is_absolute()) {
            home.join("Library")
                .join("Application Support")
                .join("VoiceDrop")
        } else {
            app_dir()
        }
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        if let Some(xdg) = non_empty_env_path("XDG_DATA_HOME").filter(|p| p.is_absolute()) {
            return xdg.join("voicedrop");
        }
        if let Some(home) = non_empty_env_path("HOME").filter(|p| p.is_absolute()) {
            return home.join(".local").join("share").join("voicedrop");
        }
        if let Some(xdg_cfg) = non_empty_env_path("XDG_CONFIG_HOME").filter(|p| p.is_absolute()) {
            return xdg_cfg.join("voicedrop");
        }
        app_dir()
    }
}

fn should_use_portable_dir(
    exe_dir: &Path,
    is_macos: bool,
    windows_roots: &[PathBuf],
) -> bool {
    if is_macos && is_macos_bundle_macos_dir(exe_dir) {
        return false;
    }
    if !windows_roots.is_empty()
        && is_windows_installer_dir(exe_dir, windows_roots)
        && !has_portable_marker(exe_dir)
    {
        return false;
    }
    is_writable(exe_dir)
}

/// Portable when the install folder is writable (folder copy) and not a
/// standard installer/bundle location; otherwise the per-user data dir.
/// Cached once per process so concurrent commands never flip base directories.
fn base_dir() -> PathBuf {
    static BASE: OnceLock<PathBuf> = OnceLock::new();
    BASE.get_or_init(|| {
        let exe_dir = app_dir();
        #[cfg(windows)]
        let roots = windows_installer_roots();
        #[cfg(not(windows))]
        let roots: Vec<PathBuf> = Vec::new();
        if should_use_portable_dir(&exe_dir, cfg!(target_os = "macos"), &roots) {
            exe_dir
        } else {
            let dir = user_data_dir();
            let _ = std::fs::create_dir_all(&dir);
            #[cfg(unix)]
            restrict(&dir, 0o700);
            dir
        }
    })
    .clone()
}

#[cfg(unix)]
fn restrict(path: &Path, mode: u32) {
    use std::os::unix::fs::PermissionsExt;
    let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode));
}

fn data_dir() -> PathBuf {
    let dir = base_dir().join("data");
    let _ = std::fs::create_dir_all(&dir);
    #[cfg(unix)]
    restrict(&dir, 0o700);
    dir
}

fn accounts_dir() -> PathBuf {
    let dir = data_dir().join("accounts");
    let _ = std::fs::create_dir_all(&dir);
    #[cfg(unix)]
    restrict(&dir, 0o700);
    dir
}

fn config_path() -> PathBuf {
    data_dir().join("config.json")
}

fn runtime_dir() -> PathBuf {
    base_dir().join("runtime")
}

fn ensure_runtime_dir() -> Result<PathBuf, String> {
    let dir = runtime_dir();
    std::fs::create_dir_all(&dir)
        .map_err(|error| format!("cannot create runtime directory {}: {error}", dir.display()))?;
    #[cfg(unix)]
    restrict(&dir, 0o700);
    Ok(dir)
}

fn managed_python() -> PathBuf {
    let venv = runtime_dir().join("python");
    if cfg!(windows) {
        venv.join("Scripts").join("python.exe")
    } else {
        venv.join("bin").join("python3")
    }
}

fn local_tool(name: &str) -> PathBuf {
    let file = if cfg!(windows) {
        format!("{name}.exe")
    } else {
        name.to_string()
    };
    app_dir().join("bin").join(file)
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
struct Account {
    key: String,
    #[serde(default)]
    session: String,
    #[serde(default)]
    name: String,
    #[serde(default)]
    username: String,
    #[serde(default)]
    phone: String,
}

impl Account {
    fn label(&self) -> String {
        if !self.name.is_empty() && !self.username.is_empty() {
            format!("{} · @{}", self.name, self.username)
        } else if !self.name.is_empty() {
            self.name.clone()
        } else if !self.username.is_empty() {
            format!("@{}", self.username)
        } else if !self.phone.is_empty() {
            self.phone.clone()
        } else {
            self.key.clone()
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct Config {
    #[serde(default = "default_api_id")]
    api_id: u64,
    #[serde(default = "default_api_hash")]
    api_hash: String,
    #[serde(default)]
    python: Option<String>,
    #[serde(default)]
    account: String,
    #[serde(default)]
    accounts: Vec<Account>,
    #[serde(default)]
    chat: String,
    /// Recipient per account key; `chat` above is the legacy mirror of the
    /// active entry.
    #[serde(default)]
    chats: BTreeMap<String, String>,
    #[serde(default = "default_theme")]
    theme: String,
}

fn default_theme() -> String {
    "gruvbox-dark".into()
}

fn default_api_id() -> u64 {
    option_env!("VOICEDROP_API_ID")
        .and_then(|value| value.parse::<u64>().ok())
        .unwrap_or(0)
}

fn default_api_hash() -> String {
    option_env!("VOICEDROP_API_HASH")
        .map(str::to_string)
        .unwrap_or_default()
}

impl Default for Config {
    fn default() -> Self {
        Self {
            api_id: default_api_id(),
            api_hash: default_api_hash(),
            python: None,
            account: String::new(),
            accounts: Vec::new(),
            chat: String::new(),
            chats: BTreeMap::new(),
            theme: default_theme(),
        }
    }
}

static CONFIG_LOCK: Mutex<()> = Mutex::new(());

fn lock_config() -> std::sync::MutexGuard<'static, ()> {
    CONFIG_LOCK
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

fn unix_ts() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|elapsed| elapsed.as_secs())
        .unwrap_or(0)
}

fn write_atomic_private(path: &Path, content: &[u8]) -> Result<(), String> {
    let parent = path
        .parent()
        .ok_or_else(|| format!("invalid target path {}", path.display()))?;
    std::fs::create_dir_all(parent)
        .map_err(|error| format!("cannot create {}: {error}", parent.display()))?;
    #[cfg(unix)]
    restrict(parent, 0o700);
    let file_name = path
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("file");
    let tmp = parent.join(format!(
        ".{file_name}.{}.{}.tmp",
        std::process::id(),
        next_unique_id()
    ));
    let write_res = (|| -> std::io::Result<()> {
        let mut file = create_private_new(&tmp)?;
        file.write_all(content)?;
        file.flush()?;
        Ok(())
    })();
    if let Err(error) = write_res {
        let _ = std::fs::remove_file(&tmp);
        return Err(format!("cannot write {}: {error}", tmp.display()));
    }
    #[cfg(unix)]
    restrict(&tmp, 0o600);

    let mut last_err = None;
    for attempt in 0..4 {
        match std::fs::rename(&tmp, path) {
            Ok(()) => return Ok(()),
            Err(error)
                if cfg!(windows)
                    && error.kind() == std::io::ErrorKind::PermissionDenied
                    && attempt < 3 =>
            {
                last_err = Some(error);
                std::thread::sleep(Duration::from_millis(15));
            }
            Err(error) => {
                last_err = Some(error);
                break;
            }
        }
    }
    let _ = std::fs::remove_file(&tmp);
    Err(format!(
        "cannot save {}: {}",
        path.display(),
        last_err
            .map(|error| error.to_string())
            .unwrap_or_else(|| "rename failed".into())
    ))
}

/// Write through a unique sibling temp file so an interrupted save never leaves
/// half a config behind; `rename` is atomic within one directory.
fn save_config_to(path: &Path, config: &Config) -> Result<(), String> {
    let text = serde_json::to_string_pretty(config)
        .map_err(|error| format!("cannot serialize config: {error}"))?;
    write_atomic_private(path, text.as_bytes())
}

fn save_config_locked(config: &Config) -> Result<(), String> {
    save_config_to(&config_path(), config)
}

/// Keep a config we cannot parse instead of overwriting it with defaults.
/// Uses collision-safe backup filenames so two corrupt files never clobber each other.
fn set_config_aside(path: &Path) -> Option<PathBuf> {
    if !path.exists() {
        return None;
    }
    let ts = unix_ts();
    let base_name = path
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("config.json");
    for suffix in 0u64..1000 {
        let candidate_name = if suffix == 0 {
            format!("{base_name}.corrupt-{ts}")
        } else {
            format!(
                "{base_name}.corrupt-{ts}-{}-{}",
                std::process::id(),
                next_unique_id()
            )
        };
        let aside = path.with_file_name(candidate_name);
        if aside.exists() {
            continue;
        }
        if std::fs::rename(path, &aside).is_ok() {
            return Some(aside);
        }
    }
    None
}

fn load_config_from(path: &Path) -> Result<Config, String> {
    match std::fs::read_to_string(path) {
        Ok(text) => match serde_json::from_str::<Config>(&text) {
            Ok(mut config) => {
                if migrate_chats(&mut config) {
                    let _ = save_config_to(path, &config);
                }
                Ok(config)
            }
            Err(_) => {
                set_config_aside(path);
                let config = Config::default();
                let _ = save_config_to(path, &config);
                Ok(config)
            }
        },
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            let config = Config::default();
            let _ = save_config_to(path, &config);
            Ok(config)
        }
        Err(error) => Err(format!("cannot read {}: {error}", path.display())),
    }
}

fn load_config_locked() -> Result<Config, String> {
    load_config_from(&config_path())
}

fn load_config() -> Result<Config, String> {
    let _guard = lock_config();
    load_config_locked()
}

/// Read, mutate and persist the config under a single lock so two commands
/// cannot lose each other's update. Only writes when `body` reports a change.
fn update_config_if<R>(body: impl FnOnce(&mut Config) -> (bool, R)) -> Result<(Config, R), String> {
    let _guard = lock_config();
    let mut config = load_config_locked()?;
    let (changed, result) = body(&mut config);
    if changed {
        save_config_locked(&config)?;
    }
    Ok((config, result))
}

/// The legacy `chat` belongs to the active account; seed `chats` from it once.
fn migrate_chats(config: &mut Config) -> bool {
    if !config.chats.is_empty() || config.chat.trim().is_empty() || config.account.is_empty() {
        return false;
    }
    config
        .chats
        .insert(config.account.clone(), config.chat.clone());
    true
}

/// Recipient for one account. When per-account chats exist and this account has
/// none, the legacy value is not reused: it belongs to somebody else.
fn chat_for(config: &Config, key: &str) -> String {
    if let Some(chat) = config.chats.get(key) {
        return chat.clone();
    }
    if config.chats.is_empty() {
        return config.chat.clone();
    }
    String::new()
}

fn account_by_key<'a>(config: &'a Config, key: &str) -> Option<&'a Account> {
    config.accounts.iter().find(|account| account.key == key)
}

fn active_account(config: &Config) -> Option<Account> {
    account_by_key(config, &config.account)
        .or_else(|| config.accounts.first())
        .cloned()
}

fn validate_filename(name: &str) -> Result<&str, String> {
    if name.is_empty()
        || name.contains('/')
        || name.contains('\\')
        || name.contains('\0')
        || name.contains(':')
    {
        return Err(format!("invalid session filename: {name:?}"));
    }
    let mut comps = Path::new(name).components();
    match (comps.next(), comps.next()) {
        (Some(Component::Normal(_)), None) => Ok(name),
        _ => Err(format!("invalid session filename: {name:?}")),
    }
}

fn session_path_in(dir: &Path, account: &Account) -> Result<PathBuf, String> {
    validate_filename(&account.key)?;
    let name = if account.session.is_empty() {
        format!("{}.session", account.key)
    } else {
        account.session.clone()
    };
    validate_filename(&name)?;
    Ok(dir.join(name))
}

fn session_path(account: &Account) -> Result<PathBuf, String> {
    session_path_in(&accounts_dir(), account)
}

fn session_sidecar_path(base: &Path, suffix: &str) -> PathBuf {
    let mut os = base.as_os_str().to_os_string();
    os.push(suffix);
    PathBuf::from(os)
}

fn hidden(command: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    #[cfg(not(windows))]
    {
        let _ = command;
    }
}

fn configure_python_env(command: &mut Command) {
    command
        .env("PYTHONUNBUFFERED", "1")
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8");
}

struct BoundedTail {
    buf: Vec<u8>,
    max_bytes: usize,
}

impl BoundedTail {
    fn new(max_bytes: usize) -> Self {
        Self {
            buf: Vec::new(),
            max_bytes,
        }
    }

    fn push(&mut self, data: &[u8]) {
        if self.max_bytes == 0 || data.is_empty() {
            return;
        }
        if data.len() >= self.max_bytes {
            self.buf.clear();
            self.buf
                .extend_from_slice(&data[data.len() - self.max_bytes..]);
            return;
        }
        let total = self.buf.len() + data.len();
        if total > self.max_bytes {
            let drop_len = total - self.max_bytes;
            self.buf.drain(..drop_len);
        }
        self.buf.extend_from_slice(data);
    }

    fn into_lossy_string(self) -> String {
        String::from_utf8_lossy(&self.buf).into_owned()
    }
}

fn drain_to_tail(mut reader: impl Read, max_bytes: usize) -> String {
    let mut tail = BoundedTail::new(max_bytes);
    let mut chunk = [0u8; 4096];
    loop {
        match reader.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => tail.push(&chunk[..n]),
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => break,
        }
    }
    tail.into_lossy_string()
}

#[cfg(windows)]
mod process_tree {
    use super::*;
    use std::ffi::c_void;
    use std::os::windows::io::AsRawHandle;
    use std::ptr;
    use std::sync::{Arc, Weak};

    #[repr(C)]
    struct JobObjectBasicLimitInformation {
        per_process_user_time_limit: i64,
        per_job_user_time_limit: i64,
        limit_flags: u32,
        minimum_working_set_size: usize,
        maximum_working_set_size: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }

    #[repr(C)]
    struct IoCounters {
        read_operation_count: u64,
        write_operation_count: u64,
        other_operation_count: u64,
        read_transfer_count: u64,
        write_transfer_count: u64,
        other_transfer_count: u64,
    }

    #[repr(C)]
    struct JobObjectExtendedLimitInformation {
        basic_limit_information: JobObjectBasicLimitInformation,
        io_info: IoCounters,
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateJobObjectW(
            lp_job_attributes: *const c_void,
            lp_name: *const u16,
        ) -> isize;
        fn SetInformationJobObject(
            h_job: isize,
            job_object_information_class: u32,
            lp_job_object_information: *const c_void,
            cb_job_object_information_length: u32,
        ) -> i32;
        fn AssignProcessToJobObject(h_job: isize, h_process: isize) -> i32;
        fn TerminateJobObject(h_job: isize, u_exit_code: u32) -> i32;
        fn CloseHandle(h_object: isize) -> i32;
    }

    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS: u32 = 9;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x0000_2000;

    pub struct JobHandle {
        raw: Mutex<Option<isize>>,
    }

    impl JobHandle {
        pub fn create_and_assign(child: &Child) -> Option<Arc<Self>> {
            // SAFETY: null security attributes and unnamed job object are valid.
            let job = unsafe { CreateJobObjectW(ptr::null(), ptr::null()) };
            if job == 0 {
                return None;
            }
            let handle = Arc::new(Self {
                raw: Mutex::new(Some(job)),
            });

            let mut info: JobObjectExtendedLimitInformation = unsafe { std::mem::zeroed() };
            info.basic_limit_information.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            // SAFETY: `info` matches Win32 JOBOBJECT_EXTENDED_LIMIT_INFORMATION layout and size.
            let ok = unsafe {
                SetInformationJobObject(
                    job,
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                    (&info as *const JobObjectExtendedLimitInformation).cast::<c_void>(),
                    std::mem::size_of::<JobObjectExtendedLimitInformation>() as u32,
                )
            };
            if ok == 0 {
                return None;
            }

            let process_handle = child.as_raw_handle() as isize;
            // SAFETY: `job` and `process_handle` are valid kernel handles for this call.
            let assigned = unsafe { AssignProcessToJobObject(job, process_handle) };
            if assigned == 0 {
                return None;
            }

            let mut active = ACTIVE_JOBS
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            active.retain(|weak| weak.strong_count() > 0);
            active.push(Arc::downgrade(&handle));
            Some(handle)
        }

        pub fn terminate(&self) {
            let guard = self
                .raw
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            if let Some(job) = *guard {
                // SAFETY: `job` is an open Job Object handle guarded by `self.raw`.
                unsafe {
                    let _ = TerminateJobObject(job, 1);
                }
            }
        }
    }

    impl Drop for JobHandle {
        fn drop(&mut self) {
            let mut guard = self
                .raw
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            if let Some(job) = guard.take() {
                // SAFETY: `job` is owned by this JobHandle and closed exactly once here.
                unsafe {
                    let _ = CloseHandle(job);
                }
            }
        }
    }

    static ACTIVE_JOBS: Mutex<Vec<Weak<JobHandle>>> = Mutex::new(Vec::new());

    pub struct ProcessTreeGuard {
        job: Option<Arc<JobHandle>>,
    }

    pub fn prepare_command(_command: &mut Command) {}

    impl ProcessTreeGuard {
        pub fn attach(child: &Child) -> Self {
            Self {
                job: JobHandle::create_and_assign(child),
            }
        }

        pub fn terminate(&self) {
            if let Some(job) = &self.job {
                job.terminate();
            }
        }

        pub fn disarm(&mut self) {}

        #[cfg(test)]
        pub fn is_attached(&self) -> bool {
            self.job.is_some()
        }
    }

    pub fn kill_all_active() {
        let jobs: Vec<Arc<JobHandle>> = {
            let mut active = ACTIVE_JOBS
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            active.retain(|weak| weak.strong_count() > 0);
            active.iter().filter_map(Weak::upgrade).collect()
        };
        for job in jobs {
            job.terminate();
        }
    }
}

#[cfg(unix)]
mod process_tree {
    use super::*;
    use std::os::unix::process::CommandExt;

    extern "C" {
        fn kill(pid: i32, sig: i32) -> i32;
    }

    const SIGKILL: i32 = 9;

    static ACTIVE_PGIDS: Mutex<Vec<i32>> = Mutex::new(Vec::new());

    pub struct ProcessTreeGuard {
        pgid: i32,
    }

    pub fn prepare_command(command: &mut Command) {
        command.process_group(0);
    }

    impl ProcessTreeGuard {
        pub fn attach(child: &Child) -> Self {
            let pgid = i32::try_from(child.id()).unwrap_or(0);
            if pgid > 0 {
                let mut active = ACTIVE_PGIDS
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                active.push(pgid);
            }
            Self { pgid }
        }

        pub fn terminate(&self) {
            if self.pgid > 0 {
                // SAFETY: sending SIGKILL to our dedicated child process group `-pgid`.
                unsafe {
                    let _ = kill(-self.pgid, SIGKILL);
                }
            }
        }

        pub fn disarm(&mut self) {
            if self.pgid > 0 {
                let mut active = ACTIVE_PGIDS
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                if let Some(pos) = active.iter().position(|&id| id == self.pgid) {
                    active.swap_remove(pos);
                }
                self.pgid = 0;
            }
        }
    }

    impl Drop for ProcessTreeGuard {
        fn drop(&mut self) {
            self.disarm();
        }
    }

    pub fn kill_all_active() {
        let pgids: Vec<i32> = {
            let active = ACTIVE_PGIDS
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            active.clone()
        };
        for pgid in pgids {
            if pgid > 0 {
                // SAFETY: sending SIGKILL to tracked active child process groups on exit.
                unsafe {
                    let _ = kill(-pgid, SIGKILL);
                }
            }
        }
    }
}

struct CommandOutput {
    success: bool,
    stdout: String,
    stderr: String,
    timed_out: bool,
}

fn run_command_with_timeout(
    mut command: Command,
    timeout: Duration,
) -> Result<CommandOutput, String> {
    let label = command_label(&command);
    command
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    hidden(&mut command);
    process_tree::prepare_command(&mut command);

    let mut child = command
        .spawn()
        .map_err(|error| format!("cannot start {label}: {error}"))?;
    let mut tree = process_tree::ProcessTreeGuard::attach(&child);

    let stdout_pipe = child.stdout.take();
    let stderr_pipe = child.stderr.take();
    let stdout_thread = stdout_pipe
        .map(|pipe| std::thread::spawn(move || drain_to_tail(pipe, MAX_CAPTURE_BYTES)));
    let stderr_thread = stderr_pipe
        .map(|pipe| std::thread::spawn(move || drain_to_tail(pipe, MAX_CAPTURE_BYTES)));

    let deadline = Instant::now().checked_add(timeout);
    let mut timed_out = false;
    let mut success = false;
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                tree.disarm();
                success = status.success();
                break;
            }
            Ok(None) => {}
            Err(error) => {
                tree.terminate();
                let _ = child.kill();
                let _ = child.wait();
                tree.disarm();
                return Err(format!("wait failed for {label}: {error}"));
            }
        }
        if deadline.is_some_and(|limit| Instant::now() >= limit) {
            tree.terminate();
            let _ = child.kill();
            let _ = child.wait();
            tree.disarm();
            timed_out = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }

    if timed_out {
        return Ok(CommandOutput {
            success: false,
            stdout: String::new(),
            stderr: format!("timed out after {}s", timeout.as_secs()),
            timed_out: true,
        });
    }

    let stdout = stdout_thread
        .and_then(|handle| handle.join().ok())
        .unwrap_or_default();
    let stderr = stderr_thread
        .and_then(|handle| handle.join().ok())
        .unwrap_or_default();
    Ok(CommandOutput {
        success,
        stdout,
        stderr,
        timed_out: false,
    })
}

fn probe_python(program: impl AsRef<OsStr>, args: &[&str]) -> Option<PathBuf> {
    let mut command = Command::new(program);
    command
        .args(args)
        .args(["-u", "-c", "import sys;print(sys.executable)"]);
    configure_python_env(&mut command);
    let output = run_command_with_timeout(command, PROBE_TIMEOUT).ok()?;
    if !output.success {
        return None;
    }
    let path = PathBuf::from(output.stdout.trim());
    path.is_file().then_some(path)
}

fn has_telethon(python: &Path) -> bool {
    if !python.is_file() {
        return false;
    }
    let mut command = Command::new(python);
    command.args(["-u", "-c", "import telethon"]);
    configure_python_env(&mut command);
    run_command_with_timeout(command, PROBE_TIMEOUT)
        .map(|out| out.success)
        .unwrap_or(false)
}

fn has_pip(python: &Path) -> bool {
    if !python.is_file() {
        return false;
    }
    let mut command = Command::new(python);
    command.args(["-u", "-m", "pip", "--version"]);
    configure_python_env(&mut command);
    run_command_with_timeout(command, PROBE_TIMEOUT)
        .map(|out| out.success)
        .unwrap_or(false)
}

fn run_checked(command: Command, timeout: Duration) -> Result<(), String> {
    let label = command_label(&command);
    let output = run_command_with_timeout(command, timeout)?;
    if output.success {
        return Ok(());
    }
    if output.timed_out {
        return Err(format!("{label} timed out after {}s", timeout.as_secs()));
    }
    let detail: String = output.stderr.trim().chars().take(400).collect();
    let detail = if detail.is_empty() {
        output.stdout.trim().chars().take(400).collect()
    } else {
        detail
    };
    Err(format!("{label} failed: {detail}"))
}

fn command_label(command: &Command) -> String {
    command.get_program().to_string_lossy().into_owned()
}

fn system_python() -> Option<PathBuf> {
    #[cfg(windows)]
    let candidate_names = ["python.exe", "python3.exe"];
    #[cfg(not(windows))]
    let candidate_names = ["python3", "python"];

    for name in candidate_names {
        for candidate in path_tool_candidates(name) {
            if let Some(resolved) = probe_python(&candidate, &[]) {
                return Some(resolved);
            }
        }
    }
    if let Some(resolved) = probe_python("python3", &[]) {
        return Some(resolved);
    }
    if let Some(resolved) = probe_python("python", &[]) {
        return Some(resolved);
    }
    #[cfg(windows)]
    if let Some(resolved) = probe_python("py", &["-3"]) {
        return Some(resolved);
    }
    None
}

/// Split the `Path` value of a `reg query` dump into directories (case-insensitive).
#[cfg(test)]
fn parse_reg_path(text: &str) -> Vec<String> {
    let mut dirs = Vec::new();
    for line in text.lines() {
        let trimmed = line.trim_start();
        let lower = trimmed.to_ascii_lowercase();
        let Some(rest) = lower
            .strip_prefix("path")
            .filter(|after| after.starts_with(char::is_whitespace))
            .map(|_| trimmed[4..].trim_start())
        else {
            continue;
        };
        let rest_lower = rest.to_ascii_lowercase();
        let value_offset = if rest_lower.starts_with("reg_expand_sz") {
            "reg_expand_sz".len()
        } else if rest_lower.starts_with("reg_sz") {
            "reg_sz".len()
        } else {
            continue;
        };
        let value = rest[value_offset..].trim();
        for part in value.split(';') {
            let part = part.trim();
            if !part.is_empty() {
                dirs.push(part.to_string());
            }
        }
    }
    dirs
}

/// Expand `%VAR%` segments; unknown variables stay literal.
#[cfg(any(windows, test))]
fn expand_env_vars(value: &str) -> String {
    let mut out = String::new();
    let mut rest = value;
    while let Some(start) = rest.find('%') {
        out.push_str(&rest[..start]);
        let tail = &rest[start + 1..];
        let Some(end) = tail.find('%') else {
            out.push('%');
            rest = tail;
            continue;
        };
        let name = &tail[..end];
        match std::env::var(name) {
            Ok(resolved) => {
                out.push_str(&resolved);
                rest = &tail[end + 1..];
            }
            Err(_) => {
                out.push('%');
                out.push_str(name);
                out.push('%');
                rest = &tail[end + 1..];
            }
        }
    }
    out.push_str(rest);
    out
}

/// Read a Windows registry `Path` value directly via UTF-16 Win32 APIs so
/// non-ASCII directory names are never corrupted by the OEM console codepage.
#[cfg(windows)]
fn read_reg_path_value(root: isize, subkey: &str) -> Option<String> {
    use std::os::windows::ffi::OsStrExt;
    use std::ptr;

    #[link(name = "advapi32")]
    extern "system" {
        fn RegOpenKeyExW(
            h_key: isize,
            lp_sub_key: *const u16,
            ul_options: u32,
            sam_desired: u32,
            phk_result: *mut isize,
        ) -> i32;
        fn RegQueryValueExW(
            h_key: isize,
            lp_value_name: *const u16,
            lp_reserved: *mut u32,
            lp_type: *mut u32,
            lp_data: *mut u8,
            lpcb_data: *mut u32,
        ) -> i32;
        fn RegCloseKey(h_key: isize) -> i32;
    }

    const ERROR_SUCCESS: i32 = 0;
    const ERROR_MORE_DATA: i32 = 234;
    const KEY_READ: u32 = 0x0002_0019;
    const REG_SZ: u32 = 1;
    const REG_EXPAND_SZ: u32 = 2;

    let subkey_w: Vec<u16> = OsStr::new(subkey).encode_wide().chain(Some(0)).collect();
    let value_w: Vec<u16> = OsStr::new("Path").encode_wide().chain(Some(0)).collect();

    let mut hkey: isize = 0;
    // SAFETY: `subkey_w` is NUL-terminated UTF-16; `hkey` receives the opened handle.
    let status = unsafe { RegOpenKeyExW(root, subkey_w.as_ptr(), 0, KEY_READ, &mut hkey) };
    if status != ERROR_SUCCESS {
        return None;
    }

    struct KeyGuard(isize);
    impl Drop for KeyGuard {
        fn drop(&mut self) {
            // SAFETY: `self.0` was opened by `RegOpenKeyExW` and is closed once here.
            unsafe {
                let _ = RegCloseKey(self.0);
            }
        }
    }
    let _guard = KeyGuard(hkey);

    let mut value_type: u32 = 0;
    let mut byte_len: u32 = 0;
    let mut buf: Vec<u16> = Vec::new();
    for _ in 0..4 {
        // SAFETY: `value_w` is NUL-terminated UTF-16; null data buffer queries size.
        let status = unsafe {
            RegQueryValueExW(
                hkey,
                value_w.as_ptr(),
                ptr::null_mut(),
                &mut value_type,
                ptr::null_mut(),
                &mut byte_len,
            )
        };
        if status != ERROR_SUCCESS || byte_len == 0 {
            return None;
        }
        if value_type != REG_SZ && value_type != REG_EXPAND_SZ {
            return None;
        }
        let u16_len = (byte_len as usize).div_ceil(2) + 1;
        buf.resize(u16_len, 0);
        let mut out_bytes = (buf.len() * 2) as u32;
        // SAFETY: `buf` is allocated with `out_bytes` bytes.
        let status = unsafe {
            RegQueryValueExW(
                hkey,
                value_w.as_ptr(),
                ptr::null_mut(),
                &mut value_type,
                buf.as_mut_ptr().cast::<u8>(),
                &mut out_bytes,
            )
        };
        if status == ERROR_MORE_DATA {
            continue;
        }
        if status != ERROR_SUCCESS {
            return None;
        }
        let actual_u16 = (out_bytes as usize) / 2;
        let slice = &buf[..actual_u16.min(buf.len())];
        let trimmed = match slice.iter().position(|&c| c == 0) {
            Some(pos) => &slice[..pos],
            None => slice,
        };
        return Some(String::from_utf16_lossy(trimmed));
    }
    None
}

fn push_unique_dir(dirs: &mut Vec<PathBuf>, dir: PathBuf) {
    if dir.as_os_str().is_empty() {
        return;
    }
    let already_present = if cfg!(windows) {
        dirs.iter()
            .any(|existing| existing.as_os_str().eq_ignore_ascii_case(dir.as_os_str()))
    } else {
        dirs.iter().any(|existing| existing == &dir)
    };
    if !already_present {
        dirs.push(dir);
    }
}

/// Directories to search for companion tools (`python`, `ffmpeg`, `uv`).
/// Read fresh on every call so tools installed while the app is open are found
/// without restarting.
fn search_path_dirs() -> Vec<PathBuf> {
    let mut dirs: Vec<PathBuf> = Vec::new();
    if let Some(path_var) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&path_var) {
            push_unique_dir(&mut dirs, dir);
        }
    }

    #[cfg(windows)]
    {
        const HKEY_CURRENT_USER: isize = 0x8000_0001u32 as i32 as isize;
        const HKEY_LOCAL_MACHINE: isize = 0x8000_0002u32 as i32 as isize;
        for (hive, key) in [
            (HKEY_CURRENT_USER, "Environment"),
            (
                HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
            ),
        ] {
            if let Some(raw_path) = read_reg_path_value(hive, key) {
                for part in raw_path.split(';') {
                    let part = part.trim();
                    if !part.is_empty() {
                        push_unique_dir(&mut dirs, PathBuf::from(expand_env_vars(part)));
                    }
                }
            }
        }
        if let Some(local) = non_empty_env_path("LOCALAPPDATA") {
            push_unique_dir(&mut dirs, local.join("Microsoft").join("WinGet").join("Links"));
        }
        if let Some(profile) = non_empty_env_path("USERPROFILE") {
            push_unique_dir(&mut dirs, profile.join("scoop").join("shims"));
        }
        if let Some(program_data) = non_empty_env_path("ProgramData") {
            push_unique_dir(&mut dirs, program_data.join("chocolatey").join("bin"));
        }
    }

    #[cfg(unix)]
    {
        for standard in ["/opt/homebrew/bin", "/usr/local/bin"] {
            push_unique_dir(&mut dirs, PathBuf::from(standard));
        }
        if let Some(home) = non_empty_env_path("HOME") {
            push_unique_dir(&mut dirs, home.join(".local").join("bin"));
            push_unique_dir(&mut dirs, home.join(".cargo").join("bin"));
        }
    }

    dirs
}

/// Find every matching executable across `PATH`, registry PATH (Windows),
/// and standard user/package-manager tool directories.
fn path_tool_candidates(file: &str) -> Vec<PathBuf> {
    let mut found = Vec::new();
    for dir in search_path_dirs() {
        let candidate = dir.join(file);
        if candidate.is_file() {
            push_unique_dir(&mut found, candidate);
        }
    }
    found
}

fn path_tool(file: &str) -> Option<PathBuf> {
    path_tool_candidates(file).into_iter().next()
}

fn find_ffmpeg() -> Option<PathBuf> {
    let bin = if cfg!(windows) { "ffmpeg.exe" } else { "ffmpeg" };
    let mut candidates = vec![app_dir().join(bin), local_tool("ffmpeg")];
    if let Some(parent) = app_dir().parent() {
        candidates.push(parent.join("Resources").join("bin").join(bin));
    }
    #[cfg(unix)]
    candidates.push(PathBuf::from("/usr/lib/voicedrop/bin/ffmpeg"));

    if let Some(found) = candidates.into_iter().find(|path| path.is_file()) {
        return Some(found);
    }
    if let Some(found) = path_tool(bin) {
        return Some(found);
    }
    let mut command = Command::new("ffmpeg");
    command.arg("-version");
    if run_command_with_timeout(command, PROBE_TIMEOUT)
        .map(|out| out.success)
        .unwrap_or(false)
    {
        return Some(PathBuf::from("ffmpeg"));
    }
    None
}

const VIDEO_EXTS: [&str; 12] = [
    "mp4", "m4v", "mov", "mkv", "webm", "avi", "flv", "wmv", "3gp", "mpeg", "mpg", "ts",
];
const AUDIO_EXTS: [&str; 15] = [
    "3gp", "aac", "aif", "aiff", "amr", "caf", "flac", "m4a", "m4b", "mp3", "oga", "ogg", "opus",
    "wav", "wma",
];
const AUDIO_PASSTHROUGH_EXTS: [&str; 3] = ["ogg", "oga", "opus"];

fn file_needs_ffmpeg(path: &str) -> bool {
    let extension = Path::new(path)
        .extension()
        .map(|extension| extension.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    if VIDEO_EXTS.contains(&extension.as_str()) {
        return true;
    }
    AUDIO_EXTS.contains(&extension.as_str())
        && !AUDIO_PASSTHROUGH_EXTS.contains(&extension.as_str())
}

/// Whether this batch has to be transcoded at all: video (always a circle) and
/// non-Opus audio are re-encoded, a plain document is uploaded untouched.
fn needs_ffmpeg(paths: &[String]) -> bool {
    paths.iter().any(|path| file_needs_ffmpeg(path))
}

fn missing_ffmpeg_error(paths: &[String]) -> String {
    let names: Vec<String> = paths
        .iter()
        .filter(|path| file_needs_ffmpeg(path))
        .map(|path| {
            Path::new(path)
                .file_name()
                .map(|name| name.to_string_lossy().into_owned())
                .unwrap_or_else(|| path.clone())
        })
        .collect();
    format!(
        "ffmpeg is needed for: {} (put ffmpeg on PATH or next to the app)",
        names.join(", ")
    )
}

#[derive(Debug, Serialize)]
struct Runtime {
    ok: bool,
    python: String,
    ffmpeg: String,
    error: Option<String>,
}

fn find_uv() -> Option<PathBuf> {
    let bin = if cfg!(windows) { "uv.exe" } else { "uv" };
    let mut candidates = vec![local_tool("uv"), app_dir().join(bin)];
    if let Some(parent) = app_dir().parent() {
        candidates.push(parent.join("Resources").join("bin").join(bin));
    }
    #[cfg(unix)]
    candidates.push(PathBuf::from("/usr/lib/voicedrop/bin/uv"));

    if let Some(found) = candidates.into_iter().find(|path| path.is_file()) {
        return Some(found);
    }
    if let Some(found) = path_tool(bin) {
        return Some(found);
    }
    let mut command = Command::new("uv");
    command.arg("--version");
    run_command_with_timeout(command, PROBE_TIMEOUT)
        .map(|output| output.success)
        .unwrap_or(false)
        .then(|| PathBuf::from("uv"))
}

fn provision_with_uv(uv: &Path) -> Result<(), String> {
    let venv = ensure_runtime_dir()?.join("python");
    let managed = managed_python();
    if venv.exists() && (!managed.is_file() || !has_pip(&managed)) {
        let _ = std::fs::remove_dir_all(&venv);
    }
    let mut command = Command::new(uv);
    command
        .args(["venv", "--seed", "--python", "3.12", "--allow-existing"])
        .arg(&venv);
    run_checked(command, INSTALL_TIMEOUT)?;

    if !managed.is_file() {
        return Err(format!(
            "uv venv produced no interpreter at {}",
            managed.display()
        ));
    }
    let mut pip = Command::new(uv);
    pip.args(["pip", "install", "--python"])
        .arg(&managed)
        .arg("telethon>=1.43.2");
    run_checked(pip, INSTALL_TIMEOUT)?;
    Ok(())
}

fn provision_with_python(base: &Path) -> Result<(), String> {
    let venv = ensure_runtime_dir()?.join("python");
    let managed = managed_python();
    if !managed.is_file() || !has_pip(&managed) {
        if venv.exists() {
            let _ = std::fs::remove_dir_all(&venv);
        }
        let mut command = Command::new(base);
        command.args(["-u", "-m", "venv"]).arg(&venv);
        configure_python_env(&mut command);
        run_checked(command, INSTALL_TIMEOUT)?;
        if !managed.is_file() || !has_pip(&managed) {
            let _ = std::fs::remove_dir_all(&venv);
            return Err(format!(
                "venv at {} has no working pip (ensure python3-venv/ensurepip is installed)",
                venv.display()
            ));
        }
    }
    let mut pip = Command::new(&managed);
    pip.args([
        "-u",
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "--no-warn-script-location",
        "telethon>=1.43.2",
    ]);
    configure_python_env(&mut pip);
    run_checked(pip, INSTALL_TIMEOUT)?;
    Ok(())
}

static PYTHON_PROVISION_LOCK: Mutex<()> = Mutex::new(());

fn acquire_python_file_lock() -> Option<std::fs::File> {
    let lock_path = ensure_runtime_dir().ok()?.join("python.lock");
    let file = open_lock_file(&lock_path).ok()?;
    file.lock().ok()?;
    Some(file)
}

fn ensure_python(config: &Config) -> Result<PathBuf, String> {
    let _mem_guard = PYTHON_PROVISION_LOCK
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    let _file_guard = acquire_python_file_lock();

    let managed = managed_python();
    if has_telethon(&managed) {
        return Ok(managed);
    }
    if let Some(configured) = config.python.as_ref().map(PathBuf::from) {
        if has_telethon(&configured) {
            return Ok(configured);
        }
    }

    let mut errors: Vec<String> = Vec::new();

    if let Some(uv) = find_uv() {
        if let Err(error) = provision_with_uv(&uv) {
            errors.push(format!("uv: {error}"));
        }
    }

    if !has_telethon(&managed) {
        match system_python() {
            Some(base) => {
                if let Err(error) = provision_with_python(&base) {
                    errors.push(format!("python: {error}"));
                }
            }
            None => errors.push("no system python found".into()),
        }
    }

    if has_telethon(&managed) {
        Ok(managed)
    } else if errors.is_empty() {
        Err("could not provision the python runtime".into())
    } else {
        Err(errors.join("; "))
    }
}

fn short(text: &str, max: usize) -> String {
    let line = text
        .lines()
        .rev()
        .find(|line| !line.trim().is_empty())
        .unwrap_or("")
        .trim();
    let mut out: String = line.chars().take(max).collect();
    if line.chars().count() > max {
        out.push('\u{2026}');
    }
    out
}

fn absorb(
    value: serde_json::Value,
    on_event: Option<&dyn Fn(serde_json::Value)>,
    result: &mut Option<serde_json::Value>,
) {
    if value.get("event").is_some() {
        if let Some(callback) = on_event {
            callback(value);
        }
    } else {
        *result = Some(value);
    }
}

/// Overall budget for one sender run; `0` disables the deadline.
fn send_timeout_secs() -> u64 {
    std::env::var("VOICEDROP_SEND_TIMEOUT")
        .ok()
        .and_then(|value| value.trim().parse::<u64>().ok())
        .unwrap_or(1800)
}

fn flag_os(flag: &str, value: impl AsRef<OsStr>) -> OsString {
    let mut arg = OsString::from(flag);
    arg.push("=");
    arg.push(value.as_ref());
    arg
}

fn run_sender(
    config: &Config,
    python: &Path,
    session: &Path,
    extra: &[String],
    on_event: Option<&dyn Fn(serde_json::Value)>,
) -> serde_json::Value {
    run_sender_with_env(config, python, session, extra, on_event, &[])
}

fn run_sender_with_env(
    config: &Config,
    python: &Path,
    session: &Path,
    extra: &[String],
    on_event: Option<&dyn Fn(serde_json::Value)>,
    env: &[(&str, &str)],
) -> serde_json::Value {
    let script = match sender_script() {
        Ok(script) => script,
        Err(error) => {
            return serde_json::json!({
                "ok": false,
                "error": format!("cannot prepare sender script: {error}")
            })
        }
    };

    let mut command = Command::new(python);
    command
        .arg("-u")
        .arg(&script)
        .arg(flag_os("--session", session))
        // Credentials travel through the environment: argv is readable by any
        // process on the machine.
        .env("VOICEDROP_API_ID", config.api_id.to_string())
        .env("VOICEDROP_API_HASH", &config.api_hash);
    configure_python_env(&mut command);
    for (key, value) in env {
        command.env(key, value);
    }
    if let Some(ffmpeg) = find_ffmpeg() {
        command.arg(flag_os("--ffmpeg", ffmpeg));
    }
    for arg in extra {
        command.arg(arg);
    }
    command
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    hidden(&mut command);
    process_tree::prepare_command(&mut command);

    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(error) => {
            return serde_json::json!({
                "ok": false,
                "error": format!("cannot run {}: {error}", python.display())
            })
        }
    };
    let mut tree = process_tree::ProcessTreeGuard::attach(&child);

    let stdout = match child.stdout.take() {
        Some(stdout) => stdout,
        None => {
            tree.terminate();
            let _ = child.kill();
            let _ = child.wait();
            tree.disarm();
            return serde_json::json!({ "ok": false, "error": "sender stdout was not captured" });
        }
    };
    let stderr = child.stderr.take();

    let (tx, rx) = std::sync::mpsc::channel::<serde_json::Value>();
    let reader = std::thread::spawn(move || {
        let mut buf_reader = BufReader::new(stdout);
        let mut line_buf = Vec::new();
        let mut tail = BoundedTail::new(MAX_CAPTURE_BYTES);
        loop {
            line_buf.clear();
            match buf_reader.read_until(b'\n', &mut line_buf) {
                Ok(0) => break,
                Ok(_) => {
                    tail.push(&line_buf);
                    let line = String::from_utf8_lossy(&line_buf);
                    let trimmed = line.trim();
                    if trimmed.is_empty() {
                        continue;
                    }
                    if let Ok(value) = serde_json::from_str::<serde_json::Value>(trimmed) {
                        if value.is_object() && tx.send(value).is_err() {
                            break;
                        }
                    }
                }
                Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
                Err(_) => break,
            }
        }
        tail.into_lossy_string()
    });
    let error_reader =
        stderr.map(|stderr| std::thread::spawn(move || drain_to_tail(stderr, MAX_CAPTURE_BYTES)));

    let timeout_secs = send_timeout_secs();
    let deadline = if timeout_secs == 0 {
        None
    } else {
        Instant::now().checked_add(Duration::from_secs(timeout_secs))
    };
    let mut result: Option<serde_json::Value> = None;
    let mut exit_code: Option<i32> = None;
    let mut timed_out = false;
    let mut wait_error: Option<String> = None;
    loop {
        while let Ok(value) = rx.try_recv() {
            absorb(value, on_event, &mut result);
        }
        match child.try_wait() {
            Ok(Some(status)) => {
                tree.disarm();
                exit_code = Some(status.code().unwrap_or(-1));
                break;
            }
            Ok(None) => {}
            Err(error) => {
                tree.terminate();
                let _ = child.kill();
                let _ = child.wait();
                tree.disarm();
                wait_error = Some(error.to_string());
                break;
            }
        }
        if deadline.is_some_and(|limit| Instant::now() >= limit) {
            tree.terminate();
            let _ = child.kill();
            let _ = child.wait();
            tree.disarm();
            timed_out = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(50));
    }

    // A killed child may leave a helper holding the pipe if tree termination
    // raced, so timeout/wait-error paths must not block on reader joins.
    if timed_out {
        while let Ok(value) = rx.try_recv() {
            absorb(value, on_event, &mut result);
        }
        return serde_json::json!({
            "ok": false,
            "error": format!("sender timed out after {timeout_secs}s")
        });
    }
    if let Some(error) = wait_error {
        while let Ok(value) = rx.try_recv() {
            absorb(value, on_event, &mut result);
        }
        return serde_json::json!({
            "ok": false,
            "error": format!("sender wait failed: {error}")
        });
    }

    // The reader finishes once the pipe closes, so joining it guarantees every
    // line the child wrote has been delivered.
    let stdout_text = reader.join().unwrap_or_default();
    while let Ok(value) = rx.try_recv() {
        absorb(value, on_event, &mut result);
    }
    let stderr_text = error_reader
        .and_then(|handle| handle.join().ok())
        .unwrap_or_default();

    if let Some(value) = result {
        return value;
    }
    let detail = if stdout_text.trim().is_empty() {
        short(&stderr_text, 240)
    } else {
        short(&stdout_text, 240)
    };
    serde_json::json!({
        "ok": false,
        "error": format!(
            "sender failed (exit {}): {}",
            exit_code.unwrap_or(-1),
            if detail.is_empty() { "no output".to_string() } else { detail }
        )
    })
}

fn fnv1a_64_hex(bytes: &[u8]) -> String {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for &byte in bytes {
        hash ^= u64::from(byte);
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    format!("{hash:016x}")
}

fn write_sender_script_in(dir: &Path, content: &[u8]) -> Result<PathBuf, String> {
    std::fs::create_dir_all(dir)
        .map_err(|error| format!("cannot create {}: {error}", dir.display()))?;
    #[cfg(unix)]
    restrict(dir, 0o700);

    let hash = fnv1a_64_hex(content);
    let path = dir.join(format!("tg_send-{hash}.py"));
    if let Ok(meta) = std::fs::symlink_metadata(&path) {
        if meta.file_type().is_file() && meta.len() == content.len() as u64 && meta.len() > 0 {
            return Ok(path);
        }
    }

    let tmp = dir.join(format!(
        ".tg_send-{hash}-{}-{}.tmp",
        std::process::id(),
        next_unique_id()
    ));
    let write_res = (|| -> std::io::Result<()> {
        let mut file = create_private_new(&tmp)?;
        file.write_all(content)?;
        file.flush()?;
        Ok(())
    })();
    if let Err(error) = write_res {
        let _ = std::fs::remove_file(&tmp);
        return Err(format!("cannot write {}: {error}", tmp.display()));
    }
    #[cfg(unix)]
    restrict(&tmp, 0o600);

    match std::fs::rename(&tmp, &path) {
        Ok(()) => Ok(path),
        Err(error) => {
            let _ = std::fs::remove_file(&tmp);
            if let Ok(meta) = std::fs::symlink_metadata(&path) {
                if meta.file_type().is_file()
                    && meta.len() == content.len() as u64
                    && meta.len() > 0
                {
                    return Ok(path);
                }
            }
            Err(format!("cannot install {}: {error}", path.display()))
        }
    }
}

fn sender_script() -> Result<PathBuf, String> {
    let dir = ensure_runtime_dir()?;
    write_sender_script_in(&dir, SEND_SCRIPT.as_bytes())
}

fn with_python<F>(config: &Config, body: F) -> Result<serde_json::Value, String>
where
    F: FnOnce(&Path) -> serde_json::Value,
{
    let python = ensure_python(config)?;
    Ok(body(&python))
}

#[tauri::command]
async fn prepare() -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(|| -> Result<serde_json::Value, String> {
        let config = load_config()?;
        let ffmpeg = find_ffmpeg();
        let python = ensure_python(&config);
        let resolved_python = python
            .as_ref()
            .ok()
            .map(|path| path.to_string_lossy().to_string());

        // Fill in names for accounts whose session exists but metadata is empty.
        // Network work happens outside the config lock; results are applied by
        // account key afterwards so a concurrent edit is never clobbered.
        let mut fetched: Vec<(String, String, String)> = Vec::new();
        if let Ok(python_path) = &python {
            for account in config.accounts.iter().filter(|account| account.name.is_empty()) {
                let Ok(path) = session_path(account) else {
                    continue;
                };
                if !path.is_file() {
                    continue;
                }
                let result =
                    run_sender(&config, python_path, &path, &["--whoami".to_string()], None);
                if result.get("ok").and_then(|value| value.as_bool()) == Some(true) {
                    if let Some(user) = result.get("user") {
                        fetched.push((
                            account.key.clone(),
                            user.get("name")
                                .and_then(|value| value.as_str())
                                .unwrap_or_default()
                                .to_string(),
                            user.get("username")
                                .and_then(|value| value.as_str())
                                .unwrap_or_default()
                                .to_string(),
                        ));
                    }
                }
            }
        }

        let python_changed = resolved_python
            .as_deref()
            .is_some_and(|path| config.python.as_deref() != Some(path));
        let config = if python_changed || !fetched.is_empty() {
            update_config_if(|config| {
                let mut changed = false;
                if let Some(path) = &resolved_python {
                    if config.python.as_deref() != Some(path.as_str()) {
                        config.python = Some(path.clone());
                        changed = true;
                    }
                }
                for (key, name, username) in &fetched {
                    if let Some(entry) = config.accounts.iter_mut().find(|entry| &entry.key == key)
                    {
                        if entry.name != *name || entry.username != *username {
                            entry.name = name.clone();
                            entry.username = username.clone();
                            changed = true;
                        }
                    }
                }
                (changed, ())
            })?
            .0
        } else {
            config
        };

        let runtime = Runtime {
            // Documents and Opus files need no ffmpeg, so it stays advisory.
            ok: python.is_ok(),
            python: python
                .as_ref()
                .map(|path| path.display().to_string())
                .unwrap_or_default(),
            ffmpeg: ffmpeg
                .as_ref()
                .map(|path| path.display().to_string())
                .unwrap_or_default(),
            error: match &python {
                Err(error) => Some(error.clone()),
                Ok(_) if ffmpeg.is_none() => Some(
                    "ffmpeg not found. Put ffmpeg on PATH or next to the app; it is only needed for video and non-Opus audio."
                        .to_string(),
                ),
                Ok(_) => None,
            },
        };
        Ok(serde_json::json!({ "runtime": runtime, "state": state_payload(&config) }))
    })
    .await
    .map_err(|error| error.to_string())?
}

fn state_payload(config: &Config) -> serde_json::Value {
    let active_key = active_account(config)
        .map(|account| account.key)
        .unwrap_or_default();
    serde_json::json!({
        "api_id": config.api_id,
        "api_hash": config.api_hash,
        "account": active_key,
        "chat": chat_for(config, &active_key),
        "chats": config.chats,
        "theme": config.theme,
        "data_dir": data_dir().display().to_string(),
        "accounts": config.accounts.iter().map(|account| serde_json::json!({
            "key": account.key,
            "label": account.label(),
            "phone": account.phone,
            "name": account.name,
            "username": account.username,
        })).collect::<Vec<_>>(),
    })
}

#[tauri::command]
fn current_state() -> Result<serde_json::Value, String> {
    Ok(state_payload(&load_config()?))
}

#[tauri::command]
fn set_chat(chat: String) -> Result<serde_json::Value, String> {
    let chat = chat.trim().to_string();
    if chat.is_empty() {
        return Ok(state_payload(&load_config()?));
    }
    let (config, _) = update_config_if(|config| {
        let key = active_account(config)
            .map(|account| account.key)
            .unwrap_or_default();
        let mut changed = config.chat != chat;
        // `chats` is the source of truth; `chat` stays as the legacy mirror.
        config.chat = chat.clone();
        if !key.is_empty() && config.chats.get(&key).map(String::as_str) != Some(chat.as_str()) {
            config.chats.insert(key, chat);
            changed = true;
        }
        (changed, ())
    })?;
    Ok(state_payload(&config))
}

#[tauri::command]
fn set_account(key: String) -> Result<serde_json::Value, String> {
    let (config, _) = update_config_if(|config| {
        if account_by_key(config, &key).is_some() {
            let next_chat = config.chats.get(&key).cloned().unwrap_or_default();
            let changed = config.account != key || config.chat != next_chat;
            config.account = key;
            config.chat = next_chat;
            (changed, ())
        } else {
            (false, ())
        }
    })?;
    Ok(state_payload(&config))
}

fn probe_output(command: Command) -> Option<(bool, String)> {
    let output = run_command_with_timeout(command, PROBE_TIMEOUT).ok()?;
    let stdout = output.stdout.trim().to_string();
    let stderr = output.stderr.trim().to_string();
    Some((
        output.success,
        if stdout.is_empty() { stderr } else { stdout },
    ))
}

#[tauri::command]
async fn diagnostics() -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(|| -> Result<serde_json::Value, String> {
        let config = load_config()?;
        let ensured_python = ensure_python(&config);

        let python = match &ensured_python {
            Ok(path) => {
                let mut command = Command::new(path);
                command.args([
                    "-u",
                    "-c",
                    "import sys, telethon; print(sys.version.split()[0] + ' · telethon ' + telethon.__version__)",
                ]);
                configure_python_env(&mut command);
                match probe_output(command) {
                    Some((true, detail)) => serde_json::json!({
                        "ok": true,
                        "detail": detail,
                        "path": path.display().to_string(),
                    }),
                    Some((false, detail)) => serde_json::json!({
                        "ok": false,
                        "detail": detail.lines().last().unwrap_or("python check failed"),
                    }),
                    None => serde_json::json!({ "ok": false, "detail": "cannot start python" }),
                }
            }
            Err(error) => serde_json::json!({ "ok": false, "detail": error }),
        };

        let ffmpeg = match find_ffmpeg() {
            Some(path) => {
                let mut command = Command::new(&path);
                command.arg("-version");
                match probe_output(command) {
                    Some((true, detail)) => {
                        let version = detail
                            .lines()
                            .next()
                            .unwrap_or("ffmpeg")
                            .split(" version ")
                            .nth(1)
                            .map(|rest| rest.split_whitespace().next().unwrap_or(rest))
                            .unwrap_or("ffmpeg");
                        serde_json::json!({
                            "ok": true,
                            "detail": format!("version {version}"),
                            "path": path.display().to_string(),
                        })
                    }
                    Some((false, detail)) => serde_json::json!({
                        "ok": false,
                        "detail": detail.lines().next().unwrap_or("ffmpeg check failed"),
                    }),
                    None => serde_json::json!({ "ok": false, "detail": "cannot start ffmpeg" }),
                }
            }
            None => serde_json::json!({
                "ok": false,
                "detail": if cfg!(windows) {
                    "not on PATH, next to the app, or in the PATH saved in the registry"
                } else {
                    "not on PATH, next to the app, or in standard tool directories"
                },
            }),
        };

        let telegram = match active_account(&config) {
            Some(account) => match session_path(&account) {
                Ok(session) => match &ensured_python {
                    Ok(python_path) => {
                        let result = run_sender(
                            &config,
                            python_path,
                            &session,
                            &["--whoami".to_string()],
                            None,
                        );
                        if result.get("ok").and_then(|value| value.as_bool()) == Some(true) {
                            let user = result.get("user").cloned().unwrap_or_default();
                            let name = user
                                .get("name")
                                .and_then(|value| value.as_str())
                                .unwrap_or("account");
                            let username = user
                                .get("username")
                                .and_then(|value| value.as_str())
                                .unwrap_or("");
                            let id = user
                                .get("id")
                                .and_then(|value| value.as_i64())
                                .unwrap_or_default();
                            let handle = if username.is_empty() {
                                id.to_string()
                            } else {
                                format!("@{username}")
                            };
                            serde_json::json!({
                                "ok": true,
                                "detail": format!("{name} · {handle}"),
                            })
                        } else {
                            let error = result
                                .get("error")
                                .and_then(|value| value.as_str())
                                .unwrap_or("session check failed");
                            serde_json::json!({ "ok": false, "detail": error })
                        }
                    }
                    Err(error) => serde_json::json!({ "ok": false, "detail": error }),
                },
                Err(error) => serde_json::json!({ "ok": false, "detail": error }),
            },
            None => serde_json::json!({ "ok": false, "detail": "no account logged in" }),
        };

        Ok(serde_json::json!({ "python": python, "telegram": telegram, "ffmpeg": ffmpeg }))
    })
    .await
    .map_err(|error| error.to_string())?
}

fn validate_http_url(url: &str) -> Result<&str, String> {
    let rest = url
        .strip_prefix("https://")
        .or_else(|| url.strip_prefix("http://"))
        .ok_or_else(|| "only http(s) links can be opened".to_string())?;
    if rest.is_empty() || rest.starts_with('/') || rest.starts_with('?') || rest.starts_with('#') {
        return Err("invalid http(s) URL".into());
    }
    if url
        .chars()
        .any(|ch| ch.is_ascii_control() || ch.is_control() || ch.is_whitespace())
    {
        return Err("URL contains invalid control or whitespace characters".into());
    }
    Ok(url)
}

#[cfg(windows)]
fn open_url_windows(url: &str) -> Result<(), String> {
    use std::ffi::c_void;
    use std::os::windows::ffi::OsStrExt;
    use std::ptr;

    #[link(name = "shell32")]
    extern "system" {
        fn ShellExecuteW(
            hwnd: *mut c_void,
            lp_operation: *const u16,
            lp_file: *const u16,
            lp_parameters: *const u16,
            lp_directory: *const u16,
            n_show_cmd: i32,
        ) -> isize;
    }

    const SW_SHOWNORMAL: i32 = 1;
    let operation: Vec<u16> = OsStr::new("open").encode_wide().chain(Some(0)).collect();
    let target: Vec<u16> = OsStr::new(url).encode_wide().chain(Some(0)).collect();
    // SAFETY: `operation` and `target` are NUL-terminated UTF-16 buffers valid for the call;
    // null pointers for hwnd/parameters/directory are explicitly permitted by ShellExecuteW.
    let result = unsafe {
        ShellExecuteW(
            ptr::null_mut(),
            operation.as_ptr(),
            target.as_ptr(),
            ptr::null(),
            ptr::null(),
            SW_SHOWNORMAL,
        )
    };
    if result > 32 {
        Ok(())
    } else {
        Err(format!("cannot open link (ShellExecuteW code {result})"))
    }
}

#[cfg(unix)]
fn spawn_and_reap(mut command: Command) -> Result<(), String> {
    let mut child = command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|error| error.to_string())?;
    std::thread::spawn(move || {
        let _ = child.wait();
    });
    Ok(())
}

#[tauri::command]
fn open_url(url: String) -> Result<(), String> {
    let url = validate_http_url(&url)?;
    #[cfg(windows)]
    {
        open_url_windows(url)
    }
    #[cfg(target_os = "macos")]
    {
        let mut command = Command::new("open");
        command.args(["--", url]);
        spawn_and_reap(command)
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        let mut command = Command::new("xdg-open");
        command.arg(url);
        spawn_and_reap(command)
    }
}

#[tauri::command]
fn set_theme(theme: String) -> Result<serde_json::Value, String> {
    let (config, _) = update_config_if(|config| {
        if THEMES.contains(&theme.as_str()) && config.theme != theme {
            config.theme = theme;
            (true, ())
        } else {
            (false, ())
        }
    })?;
    Ok(state_payload(&config))
}

#[tauri::command]
fn set_api_credentials(api_id: u64, api_hash: String) -> Result<serde_json::Value, String> {
    let api_hash = api_hash.trim().to_string();
    let (config, _) = update_config_if(|config| {
        if api_id > 0 && !api_hash.is_empty() {
            let changed = config.api_id != api_id || config.api_hash != api_hash;
            config.api_id = api_id;
            config.api_hash = api_hash;
            (changed, ())
        } else {
            (false, ())
        }
    })?;
    Ok(state_payload(&config))
}

fn apply_remove_account(config: &mut Config, key: &str) -> Option<Account> {
    let index = config
        .accounts
        .iter()
        .position(|account| account.key == key)?;
    let removed = config.accounts.remove(index);
    config.chats.remove(key);
    if config.account == key || account_by_key(config, &config.account).is_none() {
        config.account = config
            .accounts
            .first()
            .map(|entry| entry.key.clone())
            .unwrap_or_default();
    }
    if config.accounts.is_empty() {
        config.account.clear();
        config.chat.clear();
    } else {
        config.chat = config
            .chats
            .get(&config.account)
            .cloned()
            .unwrap_or_default();
    }
    Some(removed)
}

#[tauri::command]
fn remove_account(key: String) -> Result<serde_json::Value, String> {
    let (config, removed) = update_config_if(|config| match apply_remove_account(config, &key) {
        Some(account) => (true, Some(account)),
        None => (false, None),
    })?;
    if let Some(account) = removed {
        if let Ok(path) = session_path(&account) {
            let _ = std::fs::remove_file(&path);
            for suffix in ["-journal", "-wal", "-shm", ".lock"] {
                let _ = std::fs::remove_file(session_sidecar_path(&path, suffix));
            }
        }
    }
    Ok(state_payload(&config))
}

#[tauri::command]
async fn list_targets() -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(|| -> Result<serde_json::Value, String> {
        let config = load_config()?;
        let account = match active_account(&config) {
            Some(account) => account,
            None => return Ok(serde_json::json!({ "ok": false, "error": "no account logged in" })),
        };
        let session = match session_path(&account) {
            Ok(session) => session,
            Err(error) => return Ok(serde_json::json!({ "ok": false, "error": error })),
        };
        with_python(&config, |python| {
            run_sender(
                &config,
                python,
                &session,
                &["--list-targets".into(), "--limit=50".into()],
                None,
            )
        })
    })
    .await
    .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn send_files(
    app: tauri::AppHandle,
    account: String,
    chat: String,
    paths: Vec<String>,
) -> Result<serde_json::Value, String> {
    if paths.is_empty() {
        return Ok(serde_json::json!({ "ok": false, "error": "no files dropped" }));
    }
    let chat = chat.trim().to_string();
    if chat.is_empty() {
        return Ok(serde_json::json!({ "ok": false, "error": "no recipient selected" }));
    }
    // The caller froze account/chat when the batch was queued: never consult
    // the active account or config.chat here.
    let requested = account;
    tauri::async_runtime::spawn_blocking(move || -> Result<serde_json::Value, String> {
        let config = load_config()?;
        let account = match account_by_key(&config, &requested) {
            Some(account) => account.clone(),
            None => {
                return Ok(serde_json::json!({
                    "ok": false,
                    "error": "account is not logged in",
                    "account": requested,
                    "chat": chat,
                }))
            }
        };
        let session = match session_path(&account) {
            Ok(session) => session,
            Err(error) => {
                return Ok(serde_json::json!({
                    "ok": false,
                    "error": error,
                    "account": account.key,
                    "chat": chat,
                }))
            }
        };
        if !session.is_file() {
            return Ok(serde_json::json!({
                "ok": false,
                "error": "this account has no session file, log in again",
                "account": account.key,
                "chat": chat,
            }));
        }
        if needs_ffmpeg(&paths) && find_ffmpeg().is_none() {
            return Ok(serde_json::json!({
                "ok": false,
                "error": missing_ffmpeg_error(&paths),
                "account": account.key,
                "chat": chat,
            }));
        }
        // audio becomes a voice note, video a circle, everything else a document
        let mut extra = vec![
            format!("--chat={chat}"),
            "--circle".to_string(),
            "--".to_string(),
        ];
        extra.extend(paths.iter().cloned());

        let handle = app.clone();
        let emit = move |value: serde_json::Value| {
            let _ = handle.emit("send-progress", value);
        };
        let mut payload = with_python(&config, |python| {
            run_sender(
                &config,
                python,
                &session,
                &extra,
                Some(&emit as &dyn Fn(serde_json::Value)),
            )
        })?;
        if let Some(object) = payload.as_object_mut() {
            object.insert("account".into(), serde_json::Value::String(account.key));
            object.insert("chat".into(), serde_json::Value::String(chat));
        }
        Ok(payload)
    })
    .await
    .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn login_start(phone: String) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || -> Result<serde_json::Value, String> {
        let config = load_config()?;
        if config.api_id == 0 || config.api_hash.trim().is_empty() {
            return Ok(serde_json::json!({
                "ok": false,
                "error": "set api_id and api_hash in settings first (my.telegram.org → API development tools)"
            }));
        }
        let session = accounts_dir().join(format!("{}.session", sanitize_key(&phone)));
        with_python(&config, |python| {
            run_sender(
                &config,
                python,
                &session,
                &[format!("--login-send-code={phone}")],
                None,
            )
        })
    })
    .await
    .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn login_code(
    phone: String,
    code: String,
    phone_hash: String,
) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || -> Result<serde_json::Value, String> {
        let config = load_config()?;
        let key = sanitize_key(&phone);
        let session = accounts_dir().join(format!("{key}.session"));
        let python = ensure_python(&config)?;
        let result = run_sender(
            &config,
            &python,
            &session,
            &[
                format!("--login-send-code={phone}"),
                format!("--login-code={code}"),
                format!("--phone-hash={phone_hash}"),
            ],
            None,
        );
        update_config_if(|config| finalize_login(config, &key, &phone, &result)).map(|(_, val)| val)
    })
    .await
    .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn login_password(phone: String, password: String) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || -> Result<serde_json::Value, String> {
        let config = load_config()?;
        let key = sanitize_key(&phone);
        let session = accounts_dir().join(format!("{key}.session"));
        let python = ensure_python(&config)?;
        let result = run_sender_with_env(
            &config,
            &python,
            &session,
            &["--login-2fa".into()],
            None,
            &[("VOICEDROP_2FA", password.as_str())],
        );
        update_config_if(|config| finalize_login(config, &key, &phone, &result)).map(|(_, val)| val)
    })
    .await
    .map_err(|error| error.to_string())?
}

fn finalize_login(
    config: &mut Config,
    key: &str,
    phone: &str,
    result: &serde_json::Value,
) -> (bool, serde_json::Value) {
    if result.get("ok").and_then(|value| value.as_bool()) == Some(true) {
        let user = result.get("user").cloned().unwrap_or_default();
        let name = user
            .get("name")
            .and_then(|value| value.as_str())
            .unwrap_or_default()
            .to_string();
        let username = user
            .get("username")
            .and_then(|value| value.as_str())
            .unwrap_or_default()
            .to_string();
        let session = format!("{key}.session");
        if let Some(account) = config.accounts.iter_mut().find(|entry| entry.key == key) {
            account.name = name;
            account.username = username;
            account.phone = phone.to_string();
            account.session = session;
        } else {
            config.accounts.push(Account {
                key: key.to_string(),
                session,
                name,
                username,
                phone: phone.to_string(),
            });
        }
        config.account = key.to_string();
        config.chat = config.chats.get(key).cloned().unwrap_or_default();
        return (
            true,
            serde_json::json!({
                "ok": true,
                "account": key,
                "state": state_payload(config),
            }),
        );
    }
    if result
        .get("needs_password")
        .and_then(|value| value.as_bool())
        == Some(true)
    {
        return (
            false,
            serde_json::json!({ "ok": false, "needs_password": true }),
        );
    }
    (false, result.clone())
}

fn sanitize_key(phone: &str) -> String {
    let digits: String = phone.chars().filter(|ch| ch.is_ascii_digit()).collect();
    if digits.is_empty() {
        "account".into()
    } else {
        digits
    }
}

fn write_oneshot_error(out: &Path, message: &str) {
    eprintln!("{message}");
    let payload = serde_json::json!({ "ok": false, "error": message });
    let text = serde_json::to_string_pretty(&payload).unwrap_or_default();
    if let Err(error) = std::fs::write(out, &text) {
        eprintln!("cannot write {}: {error}", out.display());
    }
}

fn oneshot(args: &[String]) -> i32 {
    // voice-drop --oneshot <chat> <result.json> <file> [file...]
    if args.len() < 4 {
        eprintln!("usage: voice-drop --oneshot <chat> <result.json> <file> [file...]");
        return 2;
    }
    let requested_chat = args[1].trim().to_string();
    let out = PathBuf::from(&args[2]);
    let files: Vec<String> = args[3..].to_vec();
    let config = match load_config() {
        Ok(config) => config,
        Err(error) => {
            write_oneshot_error(&out, &error);
            return 2;
        }
    };
    let account = match active_account(&config) {
        Some(account) => account,
        None => {
            write_oneshot_error(&out, "no account logged in");
            return 2;
        }
    };
    let session = match session_path(&account) {
        Ok(session) => session,
        Err(error) => {
            write_oneshot_error(&out, &error);
            return 2;
        }
    };
    if !session.is_file() {
        write_oneshot_error(&out, "this account has no session file, log in again");
        return 2;
    }
    // An empty chat argument means "whatever this account already sends to".
    let chat = if requested_chat.is_empty() {
        chat_for(&config, &account.key)
    } else {
        requested_chat
    };
    if chat.is_empty() {
        write_oneshot_error(&out, "no recipient selected");
        return 2;
    }
    if needs_ffmpeg(&files) && find_ffmpeg().is_none() {
        write_oneshot_error(&out, &missing_ffmpeg_error(&files));
        return 2;
    }
    let python = match ensure_python(&config) {
        Ok(python) => python,
        Err(error) => {
            write_oneshot_error(&out, &error);
            return 2;
        }
    };
    let mut extra = vec![
        format!("--chat={chat}"),
        "--circle".to_string(),
        "--".to_string(),
    ];
    extra.extend(files);
    let result = run_sender(&config, &python, &session, &extra, None);
    let text = serde_json::to_string_pretty(&result).unwrap_or_default();
    println!("{text}");
    if let Err(error) = std::fs::write(&out, &text) {
        eprintln!("cannot write {}: {error}", out.display());
        return 1;
    }
    if result.get("ok").and_then(|value| value.as_bool()) == Some(true) {
        0
    } else {
        1
    }
}

enum InstanceLock {
    Acquired(std::fs::File),
    AlreadyRunning,
    Failed(String),
}

fn acquire_instance_lock_at(path: &Path) -> InstanceLock {
    let Some(parent) = path.parent() else {
        return InstanceLock::Failed(format!("invalid lock path {}", path.display()));
    };
    if let Err(error) = std::fs::create_dir_all(parent) {
        return InstanceLock::Failed(format!("cannot create {}: {error}", parent.display()));
    }
    let file = match open_lock_file(path) {
        Ok(file) => file,
        Err(error) => {
            return InstanceLock::Failed(format!("cannot open {}: {error}", path.display()))
        }
    };
    match file.try_lock() {
        Ok(()) => InstanceLock::Acquired(file),
        Err(std::fs::TryLockError::WouldBlock) => InstanceLock::AlreadyRunning,
        Err(std::fs::TryLockError::Error(error)) => {
            InstanceLock::Failed(format!("cannot lock {}: {error}", path.display()))
        }
    }
}

fn acquire_instance_lock() -> InstanceLock {
    acquire_instance_lock_at(&data_dir().join("instance.lock"))
}

#[cfg(windows)]
fn attach_parent_console() {
    #[link(name = "kernel32")]
    extern "system" {
        fn AttachConsole(dw_process_id: u32) -> i32;
    }
    const ATTACH_PARENT_PROCESS: u32 = u32::MAX;
    // SAFETY: AttachConsole with ATTACH_PARENT_PROCESS is safe; failure when no
    // parent console exists or streams are redirected is harmless.
    unsafe {
        let _ = AttachConsole(ATTACH_PARENT_PROCESS);
    }
}

/// `voice-drop --doctor` — print where the companion tools were found and exit.
/// Useful for support: the GUI inherits PATH from Explorer, which can be stale.
fn doctor() -> i32 {
    let python = system_python();
    let ffmpeg = find_ffmpeg();
    let uv = find_uv();
    let report = serde_json::json!({
        "python": python.as_ref().map(|path| path.display().to_string()),
        "ffmpeg": ffmpeg.as_ref().map(|path| path.display().to_string()),
        "uv": uv.as_ref().map(|path| path.display().to_string()),
        "app_dir": app_dir().display().to_string(),
        "data_dir": data_dir().display().to_string(),
    });
    println!(
        "{}",
        serde_json::to_string_pretty(&report).unwrap_or_default()
    );
    0
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("--doctor") {
        #[cfg(windows)]
        attach_parent_console();
        std::process::exit(doctor());
    }
    if args.first().map(String::as_str) == Some("--oneshot") {
        #[cfg(windows)]
        attach_parent_console();
        std::process::exit(oneshot(&args));
    }

    let _instance_guard = match acquire_instance_lock() {
        InstanceLock::Acquired(guard) => guard,
        // Another window is already open; two instances would fight over the
        // Telethon session files.
        InstanceLock::AlreadyRunning => std::process::exit(0),
        InstanceLock::Failed(error) => {
            eprintln!("VoiceDrop: {error}");
            std::process::exit(1);
        }
    };

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            prepare,
            diagnostics,
            open_url,
            current_state,
            set_chat,
            set_theme,
            set_account,
            set_api_credentials,
            remove_account,
            list_targets,
            send_files,
            login_start,
            login_code,
            login_password
        ])
        .build(tauri::generate_context!())
        .expect("error while building VoiceDrop");

    app.run(|_app_handle, event| {
        if matches!(event, tauri::RunEvent::Exit) {
            process_tree::kill_all_active();
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    struct TempDir {
        path: PathBuf,
    }

    impl TempDir {
        fn new(label: &str) -> Self {
            let path = std::env::temp_dir().join(format!(
                "voicedrop-test-{label}-{}-{}",
                std::process::id(),
                next_unique_id()
            ));
            std::fs::create_dir_all(&path).expect("create temp test dir");
            Self { path }
        }

        fn path(&self) -> &Path {
            &self.path
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.path);
        }
    }

    #[test]
    fn sanitize_key_keeps_digits_only() {
        assert_eq!(sanitize_key("+7 (987) 654-32-10"), "79876543210");
        assert_eq!(sanitize_key("79876543210"), "79876543210");
        assert_eq!(sanitize_key(""), "account");
        assert_eq!(sanitize_key("@handle"), "account");
    }

    #[test]
    fn parses_registry_path_values_case_insensitively() {
        let text = "\r\nHKEY_CURRENT_USER\\Environment\r\n    Path    REG_EXPAND_SZ    C:\\one;%TEMP%\\bin;;  D:\\two  \r\n";
        assert_eq!(
            parse_reg_path(text),
            vec!["C:\\one", "%TEMP%\\bin", "D:\\two"]
        );
        let upper = "    PATH    REG_SZ    C:\\Alpha;C:\\Beta\r\n    PATHEXT    REG_SZ    .EXE;.CMD\r\n    MyPath    REG_SZ    C:\\Ignore\r\n";
        assert_eq!(parse_reg_path(upper), vec!["C:\\Alpha", "C:\\Beta"]);
        let lower = "    path    reg_expand_sz    C:\\Gamma\r\n";
        assert_eq!(parse_reg_path(lower), vec!["C:\\Gamma"]);
        assert!(parse_reg_path("no path value here").is_empty());
    }

    #[test]
    fn expands_known_env_and_keeps_unknown_literal() {
        assert_eq!(expand_env_vars("plain\\dir"), "plain\\dir");
        assert_eq!(
            expand_env_vars("%VOICEDROP_DEFINITELY_UNSET%\\x"),
            "%VOICEDROP_DEFINITELY_UNSET%\\x"
        );
    }

    #[test]
    fn needs_ffmpeg_matches_canonical_audio_exts_and_passthrough() {
        let check = |name: &str, expected: bool| {
            let paths = vec![name.to_string()];
            assert_eq!(needs_ffmpeg(&paths), expected, "{name}");
        };
        assert_eq!(
            AUDIO_EXTS,
            [
                "3gp", "aac", "aif", "aiff", "amr", "caf", "flac", "m4a", "m4b", "mp3", "oga",
                "ogg", "opus", "wav", "wma"
            ]
        );
        check("notes.pdf", false);
        check("track.mp3", true);
        check("book.m4b", true);
        check("memo.caf", true);
        check("legacy.alac", false);
        check("legacy.ape", false);
        check("legacy.wv", false);
        check("voice.ogg", false);
        check("voice.oga", false);
        check("voice.opus", false);
        check("clip.mp4", true);
        check("Clip.MOV", true);
        check("archive.zip", false);
        check(".mp3", false);
        check("mp3", false);
    }

    #[test]
    fn needs_ffmpeg_handles_empty_and_mixed_batches() {
        assert!(!needs_ffmpeg(&[]));
        let mixed = vec!["notes.pdf".to_string(), "track.mp3".to_string()];
        assert!(needs_ffmpeg(&mixed));
        let documents = vec!["notes.pdf".to_string(), "image.png".to_string()];
        assert!(!needs_ffmpeg(&documents));
    }

    #[test]
    fn migrate_chats_moves_the_legacy_recipient() {
        let mut legacy = Config {
            account: "79876543210".into(),
            chat: "@durov".into(),
            ..Config::default()
        };
        assert!(migrate_chats(&mut legacy));
        assert_eq!(
            legacy.chats.get("79876543210").map(String::as_str),
            Some("@durov")
        );
        assert!(!migrate_chats(&mut legacy), "a second load is a no-op");

        let mut per_account = Config {
            account: "1".into(),
            chat: "@legacy".into(),
            ..Config::default()
        };
        per_account.chats.insert("1".into(), "@own".into());
        assert!(!migrate_chats(&mut per_account));
        assert_eq!(
            per_account.chats.get("1").map(String::as_str),
            Some("@own")
        );

        let mut anonymous = Config {
            chat: "@durov".into(),
            ..Config::default()
        };
        assert!(!migrate_chats(&mut anonymous));
        assert!(anonymous.chats.is_empty());
    }

    #[test]
    fn chat_for_never_borrows_another_accounts_recipient() {
        let mut config = Config {
            chat: "@legacy".into(),
            ..Config::default()
        };
        assert_eq!(chat_for(&config, "1"), "@legacy");

        config.chats.insert("2".into(), "@second".into());
        assert_eq!(chat_for(&config, "2"), "@second");
        assert_eq!(chat_for(&config, "1"), "");
    }

    #[test]
    fn short_keeps_the_last_line_and_truncates() {
        assert_eq!(short("warning\nboom\n\n", 40), "boom");
        assert_eq!(short("", 40), "");
        assert_eq!(short(&"x".repeat(20), 5), "xxxxx\u{2026}");
    }

    #[test]
    fn sender_script_writes_hashed_file_atomically_and_reuses_it() {
        let dir = TempDir::new("sender-script");
        let content_a = b"print('alpha')\n";
        let first = write_sender_script_in(dir.path(), content_a).expect("write first");
        assert!(first.is_file());
        let name = first.file_name().unwrap().to_string_lossy();
        assert!(name.starts_with("tg_send-"));
        assert!(name.ends_with(".py"));
        assert_eq!(std::fs::read(&first).unwrap(), content_a);

        // Second call reuses the exact same path and leaves no temp files behind.
        let second = write_sender_script_in(dir.path(), content_a).expect("reuse");
        assert_eq!(first, second);
        let entries: Vec<_> = std::fs::read_dir(dir.path())
            .unwrap()
            .filter_map(Result::ok)
            .collect();
        assert_eq!(entries.len(), 1);

        // Different content produces a distinct content-hashed path.
        let content_b = b"print('beta')\n";
        let third = write_sender_script_in(dir.path(), content_b).expect("write second");
        assert_ne!(first, third);
        assert_eq!(std::fs::read(&third).unwrap(), content_b);
    }

    #[test]
    fn validate_http_url_rejects_control_chars_whitespace_and_other_schemes() {
        assert!(validate_http_url("https://my.telegram.org/apps").is_ok());
        assert!(validate_http_url("https://example.com/?a=1&b=2#frag").is_ok());
        assert!(validate_http_url("http://127.0.0.1:8080/test").is_ok());

        for bad in [
            "file:///etc/passwd",
            "javascript:alert(1)",
            "https://",
            "https:///path",
            "https://example.com/\0calc",
            "https://example.com/\r\ncalc",
            "https://example.com/ with space",
            "https://example.com/\tcalc",
        ] {
            assert!(validate_http_url(bad).is_err(), "should reject {bad:?}");
        }
    }

    #[test]
    fn portable_mode_rejects_macos_bundle_and_windows_installer_dirs_without_marker() {
        assert!(is_macos_bundle_macos_dir(Path::new(
            "/Applications/VoiceDrop.app/Contents/MacOS"
        )));
        assert!(!is_macos_bundle_macos_dir(Path::new(
            "/Applications/VoiceDrop.app/Contents/Resources"
        )));
        assert!(!is_macos_bundle_macos_dir(Path::new("/tmp/voicedrop")));

        let root = TempDir::new("portable-roots");
        let programs = root.path().join("Programs");
        let installed = programs.join("VoiceDrop");
        let sibling = root.path().join("Programs2").join("VoiceDrop");
        std::fs::create_dir_all(&installed).unwrap();
        std::fs::create_dir_all(&sibling).unwrap();

        let mac_bundle = root
            .path()
            .join("VoiceDrop.app")
            .join("Contents")
            .join("MacOS");
        std::fs::create_dir_all(&mac_bundle).unwrap();
        assert!(!should_use_portable_dir(&mac_bundle, true, &[]));

        let win_roots = vec![programs.clone()];
        assert!(!should_use_portable_dir(&installed, false, &win_roots));
        assert!(should_use_portable_dir(&sibling, false, &win_roots));

        // Explicit marker or existing data/config.json opts back into portable mode.
        std::fs::write(installed.join(".portable"), b"").unwrap();
        assert!(should_use_portable_dir(&installed, false, &win_roots));
        std::fs::remove_file(installed.join(".portable")).unwrap();

        std::fs::create_dir_all(installed.join("data")).unwrap();
        std::fs::write(installed.join("data").join("config.json"), b"{}").unwrap();
        assert!(should_use_portable_dir(&installed, false, &win_roots));
    }

    #[test]
    fn user_data_dir_windows_falls_back_cleanly_without_temp_or_cwd() {
        let app = PathBuf::from("Apps").join("VoiceDrop");
        let roaming = PathBuf::from("Users").join("u").join("AppData").join("Roaming");
        let local = PathBuf::from("Users").join("u").join("AppData").join("Local");
        let profile = PathBuf::from("Users").join("u");
        let homedrive = PathBuf::from("Home").join("u");
        assert_eq!(
            resolve_user_data_dir_windows(
                Some(roaming.clone()),
                Some(local.clone()),
                Some(profile.clone()),
                None,
                app.clone()
            ),
            roaming.join("VoiceDrop")
        );
        assert_eq!(
            resolve_user_data_dir_windows(
                None,
                Some(local.clone()),
                Some(profile.clone()),
                None,
                app.clone()
            ),
            local.join("VoiceDrop")
        );
        assert_eq!(
            resolve_user_data_dir_windows(None, None, Some(profile.clone()), None, app.clone()),
            profile.join("AppData").join("Roaming").join("VoiceDrop")
        );
        assert_eq!(
            resolve_user_data_dir_windows(None, None, None, Some(homedrive.clone()), app.clone()),
            homedrive.join("AppData").join("Roaming").join("VoiceDrop")
        );
        assert_eq!(
            resolve_user_data_dir_windows(None, None, None, None, app.clone()),
            app
        );
    }

    #[test]
    fn remove_account_and_finalize_login_never_leak_legacy_chat() {
        let mut config = Config {
            account: "1".into(),
            chat: "@alice".into(),
            accounts: vec![
                Account {
                    key: "1".into(),
                    session: "1.session".into(),
                    ..Account::default()
                },
                Account {
                    key: "2".into(),
                    session: "2.session".into(),
                    ..Account::default()
                },
            ],
            ..Config::default()
        };
        config.chats.insert("1".into(), "@alice".into());

        let removed = apply_remove_account(&mut config, "1").expect("removed account 1");
        assert_eq!(removed.key, "1");
        assert_eq!(config.account, "2");
        assert_eq!(config.chat, "");
        assert_eq!(chat_for(&config, "2"), "");
        assert!(!migrate_chats(&mut config));

        // Removing the last account clears both account and chat.
        config.chat = "@stale".into();
        let removed_last = apply_remove_account(&mut config, "2").expect("removed account 2");
        assert_eq!(removed_last.key, "2");
        assert!(config.accounts.is_empty());
        assert_eq!(config.account, "");
        assert_eq!(config.chat, "");

        // Logging in a fresh account clears any orphan legacy chat.
        config.chat = "@orphan".into();
        let ok_res = serde_json::json!({
            "ok": true,
            "user": { "name": "Bob", "username": "bob" }
        });
        let (changed, _) = finalize_login(&mut config, "3", "+3", &ok_res);
        assert!(changed);
        assert_eq!(config.account, "3");
        assert_eq!(config.chat, "");
    }

    #[test]
    fn session_path_rejects_traversal_and_sidecar_uses_os_string() {
        let dir = Path::new("accounts");
        let valid = Account {
            key: "7987".into(),
            session: "7987.session".into(),
            ..Account::default()
        };
        let resolved = session_path_in(dir, &valid).expect("valid session");
        assert_eq!(resolved, dir.join("7987.session"));
        assert_eq!(
            session_sidecar_path(&resolved, "-journal"),
            dir.join("7987.session-journal")
        );
        assert_eq!(
            session_sidecar_path(&resolved, ".lock"),
            dir.join("7987.session.lock")
        );

        for (key, session) in [
            ("7987", "../evil.session"),
            ("7987", "..\\evil.session"),
            ("7987", "/etc/passwd"),
            ("7987", "C:\\Windows\\evil.session"),
            ("7987", "sub/a.session"),
            ("7987", ".."),
            ("7987", "."),
            ("7987", "bad\0name.session"),
            ("../evil", ""),
            ("", ""),
        ] {
            let bad = Account {
                key: key.into(),
                session: session.into(),
                ..Account::default()
            };
            assert!(
                session_path_in(dir, &bad).is_err(),
                "should reject key={key:?} session={session:?}"
            );
        }
    }

    #[test]
    fn config_io_error_preserves_target_and_corrupt_backups_do_not_collide() {
        let dir = TempDir::new("config-io");

        // Passing a directory path forces a non-NotFound read error; must NOT be moved aside.
        let as_dir = dir.path().join("config.json");
        std::fs::create_dir(&as_dir).unwrap();
        assert!(load_config_from(&as_dir).is_err());
        assert!(as_dir.is_dir());
        std::fs::remove_dir(&as_dir).unwrap();

        // Corrupt JSON is moved aside with collision-safe names on repeated corruption.
        let cfg_path = dir.path().join("config.json");
        std::fs::write(&cfg_path, b"{not valid json 1").unwrap();
        let _ = load_config_from(&cfg_path).expect("recover from corrupt 1");
        std::fs::write(&cfg_path, b"{not valid json 2").unwrap();
        let _ = load_config_from(&cfg_path).expect("recover from corrupt 2");

        let backups: Vec<_> = std::fs::read_dir(dir.path())
            .unwrap()
            .filter_map(Result::ok)
            .filter(|entry| {
                entry
                    .file_name()
                    .to_string_lossy()
                    .starts_with("config.json.corrupt-")
            })
            .collect();
        assert_eq!(backups.len(), 2, "both corrupt backups must be preserved");

        // Round-trip save & load leaves no temp files.
        let cfg = Config {
            api_id: 12345,
            api_hash: "deadbeef".into(),
            ..Config::default()
        };
        save_config_to(&cfg_path, &cfg).expect("save config");
        let loaded = load_config_from(&cfg_path).expect("load config");
        assert_eq!(loaded.api_id, 12345);
        assert_eq!(loaded.api_hash, "deadbeef");
        let leftovers: Vec<_> = std::fs::read_dir(dir.path())
            .unwrap()
            .filter_map(Result::ok)
            .filter(|entry| entry.file_name().to_string_lossy().ends_with(".tmp"))
            .collect();
        assert!(leftovers.is_empty());
    }

    #[test]
    fn drain_to_tail_handles_non_utf8_and_caps_memory() {
        let mut payload = vec![0xFFu8; 80_000];
        payload.extend_from_slice(b"tail-marker-ok\n");
        let out = drain_to_tail(&payload[..], 512);
        assert!(out.ends_with("tail-marker-ok\n"));
        // 512 bytes of 0xFF decode to replacement chars (3 UTF-8 bytes each), still strictly bounded.
        assert!(out.len() <= 512 * 3);
    }

    #[test]
    fn state_payload_uses_active_account_fallback() {
        let mut config = Config {
            account: "missing".into(),
            accounts: vec![Account {
                key: "42".into(),
                session: "42.session".into(),
                name: "Alice".into(),
                ..Account::default()
            }],
            ..Config::default()
        };
        config.chats.insert("42".into(), "@saved".into());
        let payload = state_payload(&config);
        assert_eq!(payload["account"], "42");
        assert_eq!(payload["chat"], "@saved");
    }

    #[test]
    fn instance_lock_distinguishes_would_block_from_io_errors() {
        let dir = TempDir::new("instance-lock");
        let lock_path = dir.path().join("instance.lock");
        let first = acquire_instance_lock_at(&lock_path);
        assert!(matches!(first, InstanceLock::Acquired(_)));
        let second = acquire_instance_lock_at(&lock_path);
        assert!(matches!(second, InstanceLock::AlreadyRunning));
        drop(first);

        // Parent path is a regular file -> I/O error, NOT AlreadyRunning.
        let blocker = dir.path().join("not-a-dir");
        std::fs::write(&blocker, b"x").unwrap();
        let bad = acquire_instance_lock_at(&blocker.join("instance.lock"));
        assert!(matches!(bad, InstanceLock::Failed(_)));
    }

    #[test]
    fn flag_os_formats_equals_arguments() {
        assert_eq!(flag_os("--chat", "-100123"), OsString::from("--chat=-100123"));
        assert_eq!(
            flag_os("--session", Path::new("dir/-odd.session")),
            OsString::from("--session=dir/-odd.session")
        );
    }

    #[cfg(windows)]
    #[test]
    fn windows_registry_path_and_job_object_work() {
        const HKEY_LOCAL_MACHINE: isize = 0x8000_0002u32 as i32 as isize;
        let path = read_reg_path_value(
            HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        )
        .expect("HKLM Path should be readable via RegQueryValueExW");
        assert!(!path.trim().is_empty());

        let mut cmd = Command::new("ping");
        cmd.args(["-n", "30", "127.0.0.1"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        hidden(&mut cmd);
        let mut child = cmd.spawn().expect("spawn ping");
        let guard = process_tree::ProcessTreeGuard::attach(&child);
        assert!(guard.is_attached(), "Job Object should attach on Windows");
        guard.terminate();
        let status = child.wait().expect("reap terminated ping");
        assert!(!status.success());

        // Timeout helper kills hanging process promptly.
        let mut slow = Command::new("ping");
        slow.args(["-n", "30", "127.0.0.1"]);
        let out = run_command_with_timeout(slow, Duration::from_millis(250))
            .expect("timeout run returns Ok(CommandOutput)");
        assert!(out.timed_out);
        assert!(!out.success);
    }
}
