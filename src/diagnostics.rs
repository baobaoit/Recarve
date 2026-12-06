use std::{
    cell::RefCell,
    collections::BTreeMap,
    env,
    fs::OpenOptions,
    io::{BufWriter, Write},
    path::PathBuf,
    time::Instant,
};

thread_local! {
    static PROFILE: RefCell<Option<Profile>> = const { RefCell::new(None) };
}

type Operation = &'static str;

struct Profile {
    output: PathBuf,
    case: String,
    revision: String,
    stack: Vec<Frame>,
    totals: BTreeMap<(Operation, Option<Operation>, &'static str), Totals>,
    overhead: u128,
}

struct Frame {
    operation: Operation,
    scope: &'static str,
    started: Instant,
    nested: u128,
}

#[derive(Default)]
struct Totals {
    calls: u64,
    inclusive: u128,
    exclusive: u128,
}

pub(crate) struct Guard;

pub(crate) fn start() -> Result<(), String> {
    let Some(output) = env::var_os("RECARVE_DIAGNOSTICS_FILE") else {
        return Ok(());
    };
    let case =
        env::var("RECARVE_DIAGNOSTICS_CASE").map_err(|_| "RECARVE_DIAGNOSTICS_CASE is required")?;
    if case.is_empty()
        || !case
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'-' || byte == b'_')
    {
        return Err("invalid diagnostic case ID".into());
    }
    let revision = env::var("RECARVE_DIAGNOSTICS_REVISION")
        .map_err(|_| "RECARVE_DIAGNOSTICS_REVISION is required")?;
    if revision.len() != 40
        || !revision
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    {
        return Err("diagnostic revision must be a full lowercase Git SHA".into());
    }
    PROFILE.with_borrow_mut(|profile| {
        *profile = Some(Profile {
            output: PathBuf::from(output),
            case,
            revision,
            stack: Vec::new(),
            totals: BTreeMap::new(),
            overhead: 0,
        });
    });
    Ok(())
}

pub(crate) fn enter(operation: Operation, scope: &'static str) -> Option<Guard> {
    PROFILE.with_borrow_mut(|profile| {
        let profile = profile.as_mut()?;
        let hook_started = Instant::now();
        profile.stack.push(Frame {
            operation,
            scope,
            started: hook_started,
            nested: 0,
        });
        let started = Instant::now();
        let overhead = started.duration_since(hook_started).as_nanos();
        profile.overhead += overhead;
        let depth = profile.stack.len();
        if let Some(parent) = depth
            .checked_sub(2)
            .and_then(|index| profile.stack.get_mut(index))
        {
            parent.nested += overhead;
        }
        profile.stack.last_mut()?.started = started;
        Some(Guard)
    })
}

impl Drop for Guard {
    fn drop(&mut self) {
        let hook_started = Instant::now();
        PROFILE.with_borrow_mut(|profile| {
            let Some(profile) = profile.as_mut() else {
                return;
            };
            let Some(frame) = profile.stack.pop() else {
                return;
            };
            let elapsed = hook_started.duration_since(frame.started).as_nanos();
            let parent = profile.stack.last_mut();
            let key = (
                frame.operation,
                parent.as_ref().map(|item| item.operation),
                frame.scope,
            );
            let totals = profile.totals.entry(key).or_default();
            totals.calls += 1;
            totals.inclusive += elapsed;
            totals.exclusive += elapsed.saturating_sub(frame.nested);
            let overhead = hook_started.elapsed().as_nanos();
            profile.overhead += overhead;
            if let Some(parent) = parent {
                parent.nested += elapsed + overhead;
            }
        });
    }
}

pub(crate) fn finish() -> Result<(), String> {
    let Some(profile) = PROFILE.with_borrow_mut(Option::take) else {
        return Ok(());
    };
    write_profile(&profile)
        .map_err(|error| format!("write diagnostics {:?}: {error}", profile.output))
}

fn write_profile(profile: &Profile) -> std::io::Result<()> {
    let mut output = BufWriter::new(
        OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&profile.output)?,
    );
    let Profile {
        case,
        revision,
        totals,
        overhead,
        ..
    } = profile;
    write!(
        output,
        "{{\"schema_version\":1,\"case_id\":\"{case}\",\"runtime_revision\":\"{revision}\","
    )?;
    write!(
        output,
        "\"measurement_overhead_ns\":{overhead},\"operations\":["
    )?;
    let mut separator = "";
    for ((operation, parent, scope), total) in totals {
        // Operation and scope names are ASCII literals at instrumentation sites.
        let parent = parent.map_or_else(|| "null".into(), |value| format!("\"{value}\""));
        for (timing, duration) in [
            ("inclusive", total.inclusive),
            ("exclusive", total.exclusive),
        ] {
            write!(
                output,
                "{separator}\n{{\"case_id\":\"{case}\",\"runtime_revision\":\"{revision}\","
            )?;
            write!(
                output,
                "\"operation\":\"{operation}\",\"scope\":\"{scope}\",\"call_count\":{},",
                total.calls
            )?;
            write!(
                output,
                "\"total_duration_ns\":{duration},\"timing_mode\":\"{timing}\",\"parent_operation\":{parent}}}"
            )?;
            separator = ",";
        }
    }
    writeln!(output, "\n]}}")?;
    output.flush()
}
