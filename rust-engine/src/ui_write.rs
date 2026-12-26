use chrono::Utc;
use rusqlite::{params, Connection};
use serde_json::Value;
use uuid::Uuid;

use crate::engine::{Engine, TransitionStatus};

fn now_iso() -> String {
    Utc::now().to_rfc3339()
}

fn task_event_log_message(task_key: &str, event_type: &str, data: Option<&Value>) -> String {
    let mut message = format!("{task_key}: {event_type}");
    if event_type != "task_failed" {
        return message;
    }
    let Some(data) = data else {
        return message;
    };
    if let Some(error) = data.get("error").and_then(Value::as_str) {
        if !error.is_empty() {
            message.push_str(": ");
            message.push_str(error);
        }
    }
    if let Some(traceback) = data.get("traceback").and_then(Value::as_str) {
        if !traceback.is_empty() {
            message.push('\n');
            message.push_str(traceback);
        }
    }
    message
}

pub fn persist_flow_create(db_path: &str, run: &crate::engine::FlowRun) -> Result<(), String> {
    let conn = Connection::open(db_path).map_err(|e| e.to_string())?;
    persist_flow_create_with_conn(&conn, run)
}

pub fn persist_flow_create_with_conn(
    conn: &Connection,
    run: &crate::engine::FlowRun,
) -> Result<(), String> {
    let ts = now_iso();
    conn.execute(
        "INSERT OR IGNORE INTO flow_runs(id,name,state,version,created_at,updated_at,\
         parent_flow_run_id,parent_task_run_id,root_flow_run_id,execution_mode,depth) \
         VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        params![
            run.id.to_string(),
            run.name.as_str(),
            format!("{:?}", run.state).to_uppercase(),
            run.version as i64,
            ts,
            now_iso(),
            run.parent_flow_run_id.map(|u| u.to_string()),
            run.parent_task_run_id.map(|u| u.to_string()),
            run.root_flow_run_id.map(|u| u.to_string()),
            run.execution_mode.as_deref(),
            run.depth as i64,
        ],
    )
    .map_err(|e| e.to_string())?;
    crate::flow_catalog_ops::attach_flow_run_to_catalog(
        conn,
        &run.id.to_string(),
        run.name.as_str(),
    )?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
pub fn persist_task_create(
    db_path: &str,
    task: &crate::engine::TaskRun,
    planned_node_id: Option<&str>,
    kind: Option<&str>,
    child_flow_run_id: Option<&str>,
    child_deployment_run_id: Option<&str>,
    gate_open_at: Option<&str>,
    contribute_to_flow_state: bool,
) -> Result<(), String> {
    let conn = Connection::open(db_path).map_err(|e| e.to_string())?;
    persist_task_create_with_conn(
        &conn,
        task,
        planned_node_id,
        kind,
        child_flow_run_id,
        child_deployment_run_id,
        gate_open_at,
        contribute_to_flow_state,
    )
}

fn ensure_contribute_column(conn: &Connection) -> Result<(), String> {
    let mut stmt = conn
        .prepare("PRAGMA table_info(task_runs)")
        .map_err(|e| e.to_string())?;
    let cols: Vec<String> = stmt
        .query_map([], |row| row.get::<_, String>(1))
        .map_err(|e| e.to_string())?
        .filter_map(|r| r.ok())
        .collect();
    if !cols.iter().any(|c| c == "contribute_to_flow_state") {
        conn.execute(
            "ALTER TABLE task_runs ADD COLUMN contribute_to_flow_state INTEGER NOT NULL DEFAULT 1",
            [],
        )
        .map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
pub fn persist_task_create_with_conn(
    conn: &Connection,
    task: &crate::engine::TaskRun,
    planned_node_id: Option<&str>,
    kind: Option<&str>,
    child_flow_run_id: Option<&str>,
    child_deployment_run_id: Option<&str>,
    gate_open_at: Option<&str>,
    contribute_to_flow_state: bool,
) -> Result<(), String> {
    ensure_contribute_column(conn)?;
    let ts = now_iso();
    conn.execute(
        "INSERT OR IGNORE INTO task_runs(id,flow_run_id,task_name,planned_node_id,state,version,created_at,updated_at,\
         kind,child_flow_run_id,child_deployment_run_id,gate_open_at,contribute_to_flow_state) \
         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        params![
            task.id.to_string(),
            task.flow_run_id.to_string(),
            task.task_key.as_str(),
            planned_node_id,
            format!("{:?}", task.state).to_uppercase(),
            task.version as i64,
            ts,
            now_iso(),
            kind.unwrap_or("task"),
            child_flow_run_id,
            child_deployment_run_id,
            gate_open_at,
            if contribute_to_flow_state { 1_i64 } else { 0_i64 },
        ],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}

pub fn persist_flow_manifest(
    db_path: &str,
    flow_run_id: Uuid,
    manifest_json: &str,
    forecast_json: &str,
    warnings_json: &str,
    fallback_required: bool,
    source: &str,
) -> Result<(), String> {
    let conn = Connection::open(db_path).map_err(|e| e.to_string())?;
    persist_flow_manifest_with_conn(
        &conn,
        flow_run_id,
        manifest_json,
        forecast_json,
        warnings_json,
        fallback_required,
        source,
    )
}

pub fn persist_flow_manifest_with_conn(
    conn: &Connection,
    flow_run_id: Uuid,
    manifest_json: &str,
    forecast_json: &str,
    warnings_json: &str,
    fallback_required: bool,
    source: &str,
) -> Result<(), String> {
    conn.execute(
        "INSERT OR REPLACE INTO dag_manifests (flow_run_id, manifest_json, forecast_json, warnings_json, fallback_required, source, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        params![
            flow_run_id.to_string(),
            manifest_json,
            forecast_json,
            warnings_json,
            if fallback_required { 1_i64 } else { 0_i64 },
            source,
            now_iso()
        ],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}

pub fn persist_flow_transition(
    db_path: &str,
    engine: &Engine,
    run_id: Uuid,
    status: TransitionStatus,
) -> Result<(), String> {
    let conn = Connection::open(db_path).map_err(|e| e.to_string())?;
    persist_flow_transition_with_conn(&conn, engine, run_id, status)
}

pub fn persist_flow_transition_with_conn(
    conn: &Connection,
    engine: &Engine,
    run_id: Uuid,
    status: TransitionStatus,
) -> Result<(), String> {
    if status != TransitionStatus::Applied {
        return Ok(());
    }
    let run = engine
        .get_flow_run(run_id)
        .ok_or_else(|| format!("flow run not found: {run_id}"))?;
    let ev = engine
        .event_log()
        .last()
        .ok_or_else(|| "missing flow transition event".to_string())?;
    if ev.task_run_id.is_some() || ev.run_id != run_id {
        return Ok(());
    }
    let ts = now_iso();
    conn.execute(
        "UPDATE flow_runs SET state = ?, version = ?, updated_at = ? WHERE id = ?",
        params![
            format!("{:?}", run.state).to_uppercase(),
            run.version as i64,
            ts,
            run_id.to_string()
        ],
    )
    .map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT OR IGNORE INTO events(event_id,run_id,task_run_id,from_state,to_state,event_type,kind,data,timestamp) VALUES(?,?,?,?,?,?,?,?,?)",
        params![
            ev.event_id.to_string(),
            run_id.to_string(),
            Option::<String>::None,
            format!("{:?}", ev.from_state).to_uppercase(),
            format!("{:?}", ev.to_state).to_uppercase(),
            Option::<String>::None,
            ev.transition_kind,
            "{}",
            ts
        ],
    )
    .map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT INTO logs(id,flow_run_id,task_run_id,level,message,timestamp) VALUES(?,?,?,?,?,?)",
        params![
            Uuid::new_v4().to_string(),
            run_id.to_string(),
            Option::<String>::None,
            "INFO",
            format!(
                "Flow state transition {} -> {}",
                format!("{:?}", ev.from_state).to_uppercase(),
                format!("{:?}", ev.to_state).to_uppercase()
            ),
            now_iso()
        ],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}

pub fn persist_task_transition(
    db_path: &str,
    engine: &Engine,
    task_run_id: Uuid,
    event_type: &str,
    data: Option<&Value>,
    status: TransitionStatus,
) -> Result<(), String> {
    let conn = Connection::open(db_path).map_err(|e| e.to_string())?;
    persist_task_transition_with_conn(&conn, engine, task_run_id, event_type, data, status)
}

pub fn persist_task_transition_with_conn(
    conn: &Connection,
    engine: &Engine,
    task_run_id: Uuid,
    event_type: &str,
    data: Option<&Value>,
    status: TransitionStatus,
) -> Result<(), String> {
    if status != TransitionStatus::Applied {
        return Ok(());
    }
    let task = engine
        .get_task_run(task_run_id)
        .ok_or_else(|| format!("task run not found: {task_run_id}"))?;
    let ev = engine
        .event_log()
        .last()
        .ok_or_else(|| "missing task transition event".to_string())?;
    if ev.task_run_id != Some(task_run_id) {
        return Ok(());
    }
    // Batch callers already own a transaction. For a standalone transition,
    // commit the task row, event, log and optional artifact as one projection.
    let projection = if conn.is_autocommit() {
        Some(conn.unchecked_transaction().map_err(|e| e.to_string())?)
    } else {
        None
    };
    let ts = now_iso();
    conn.execute(
        "UPDATE task_runs SET state = ?, version = ?, updated_at = ? WHERE id = ?",
        params![
            format!("{:?}", task.state).to_uppercase(),
            task.version as i64,
            ts,
            task_run_id.to_string()
        ],
    )
    .map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT OR IGNORE INTO events(event_id,run_id,task_run_id,from_state,to_state,event_type,kind,data,timestamp) VALUES(?,?,?,?,?,?,?,?,?)",
        params![
            ev.event_id.to_string(),
            task.flow_run_id.to_string(),
            task_run_id.to_string(),
            format!("{:?}", ev.from_state).to_uppercase(),
            format!("{:?}", ev.to_state).to_uppercase(),
            event_type,
            Option::<String>::None,
            data.cloned().unwrap_or_else(|| Value::Object(Default::default())).to_string(),
            ts
        ],
    )
    .map_err(|e| e.to_string())?;
    let lvl = if event_type == "task_failed" {
        "ERROR"
    } else {
        "INFO"
    };
    conn.execute(
        "INSERT INTO logs(id,flow_run_id,task_run_id,level,message,timestamp) VALUES(?,?,?,?,?,?)",
        params![
            Uuid::new_v4().to_string(),
            task.flow_run_id.to_string(),
            task_run_id.to_string(),
            lvl,
            task_event_log_message(&task.task_key, event_type, data),
            now_iso()
        ],
    )
    .map_err(|e| e.to_string())?;
    if event_type == "task_completed" {
        conn.execute(
            "INSERT INTO artifacts(id,flow_run_id,task_run_id,artifact_type,key,summary,created_at) VALUES(?,?,?,?,?,?,?)",
            params![
                Uuid::new_v4().to_string(),
                task.flow_run_id.to_string(),
                task_run_id.to_string(),
                "result",
                format!("{}-result", task.task_key),
                data.cloned().unwrap_or_else(|| Value::Object(Default::default())).to_string(),
                now_iso(),
            ],
        )
        .map_err(|e| e.to_string())?;
    }
    if let Some(tx) = projection {
        tx.commit().map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::{Engine, RunState, SetTaskStateRequest};
    use serde_json::json;

    #[test]
    fn persist_flow_create_inserts_row() {
        let conn = Connection::open_in_memory().expect("db");
        conn.execute_batch(
            "CREATE TABLE flow_runs (
                id TEXT PRIMARY KEY,
                name TEXT,
                state TEXT,
                version INTEGER,
                created_at TEXT,
                updated_at TEXT,
                parent_flow_run_id TEXT,
                parent_task_run_id TEXT,
                root_flow_run_id TEXT,
                execution_mode TEXT,
                depth INTEGER
            );",
        )
        .expect("schema");
        let mut engine = Engine::new();
        let run = engine.create_flow_run("demo");
        persist_flow_create_with_conn(&conn, &run).expect("persist");
        let n: i64 = conn
            .query_row("SELECT COUNT(*) FROM flow_runs", [], |r| r.get(0))
            .expect("count");
        assert_eq!(n, 1);
        assert_eq!(run.state, RunState::Scheduled);
    }

    #[test]
    fn task_failed_log_includes_error_and_traceback() {
        let data = json!({
            "error": "intentional failure",
            "traceback": "Traceback (most recent call last):\n  boom"
        });
        assert_eq!(
            task_event_log_message("explode", "task_failed", Some(&data)),
            "explode: task_failed: intentional failure\nTraceback (most recent call last):\n  boom"
        );
        assert_eq!(
            task_event_log_message("inc", "task_completed", None),
            "inc: task_completed"
        );

        let conn = Connection::open_in_memory().expect("db");
        conn.execute_batch(
            "CREATE TABLE task_runs (
                id TEXT PRIMARY KEY,
                state TEXT,
                version INTEGER,
                updated_at TEXT
            );
            CREATE TABLE events (
                event_id TEXT PRIMARY KEY,
                run_id TEXT,
                task_run_id TEXT,
                from_state TEXT,
                to_state TEXT,
                event_type TEXT,
                kind TEXT,
                data TEXT,
                timestamp TEXT
            );
            CREATE TABLE logs (
                id TEXT PRIMARY KEY,
                flow_run_id TEXT,
                task_run_id TEXT,
                level TEXT,
                message TEXT,
                timestamp TEXT
            );",
        )
        .expect("schema");
        let mut engine = Engine::new();
        let flow = engine.create_flow_run("failing_flow");
        let task = engine.create_task_run(flow.id, "explode");
        engine
            .apply_task_checkpoint(task.id, RunState::Running, 2)
            .expect("checkpoint");
        conn.execute(
            "INSERT INTO task_runs(id, state, version, updated_at) VALUES(?1, 'RUNNING', 2, 't')",
            params![task.id.to_string()],
        )
        .expect("task row");
        let status = engine
            .set_task_state(SetTaskStateRequest {
                task_run_id: task.id,
                to_state: RunState::Failed,
                expected_version: Some(2),
                transition_token: Uuid::new_v4(),
                transition_kind: "task_failed".into(),
            })
            .expect("transition");
        persist_task_transition_with_conn(
            &conn,
            &engine,
            task.id,
            "task_failed",
            Some(&data),
            status.status,
        )
        .expect("persist");
        let message: String = conn
            .query_row("SELECT message FROM logs", [], |row| row.get(0))
            .expect("log");
        assert_eq!(
            message,
            "explode: task_failed: intentional failure\nTraceback (most recent call last):\n  boom"
        );
    }

    #[test]
    fn completed_task_projection_is_atomic_and_respects_outer_transactions() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE task_runs(id, state, version, updated_at);
             CREATE TABLE events(event_id,run_id,task_run_id,from_state,to_state,event_type,kind,data,timestamp);
             CREATE TABLE logs(id,flow_run_id,task_run_id,level,message,timestamp);"
        ).unwrap();
        let mut engine = Engine::new();
        let flow = engine.create_flow_run("flow");
        let task = engine.create_task_run(flow.id, "inc");
        engine
            .apply_task_checkpoint(task.id, RunState::Running, 2)
            .unwrap();
        conn.execute(
            "INSERT INTO task_runs VALUES(?, 'RUNNING', 2, 't')",
            [task.id.to_string()],
        )
        .unwrap();
        let response = engine
            .set_task_state(SetTaskStateRequest {
                task_run_id: task.id,
                to_state: RunState::Completed,
                expected_version: Some(2),
                transition_token: Uuid::new_v4(),
                transition_kind: "task_completed".into(),
            })
            .unwrap();
        let persist = || {
            persist_task_transition_with_conn(
                &conn,
                &engine,
                task.id,
                "task_completed",
                None,
                response.status,
            )
        };
        let projection = || {
            conn.query_row(
                "SELECT state, version, (SELECT count(*) FROM events),
                        (SELECT count(*) FROM logs) FROM task_runs",
                [],
                |r| -> rusqlite::Result<(String, i64, i64, i64)> {
                    Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
                },
            )
            .unwrap()
        };
        // Missing artifacts table forces the final write to fail.
        assert!(persist().unwrap_err().contains("artifacts"));
        assert!(conn.is_autocommit());
        assert_eq!(projection(), ("RUNNING".into(), 2, 0, 0));

        conn.execute_batch("CREATE TABLE artifacts(id,flow_run_id,task_run_id,artifact_type,key,summary,created_at); BEGIN;").unwrap();
        persist().unwrap();
        assert_eq!(projection(), ("COMPLETED".into(), 3, 1, 1));
        conn.execute_batch("ROLLBACK").unwrap();
        assert_eq!(projection(), ("RUNNING".into(), 2, 0, 0));
        persist().unwrap();
        assert!(conn.is_autocommit());
        assert_eq!(projection(), ("COMPLETED".into(), 3, 1, 1));
        assert_eq!(
            conn.query_row("SELECT count(*) FROM artifacts", [], |r| r.get::<_, i64>(0))
                .unwrap(),
            1
        );
    }
}
