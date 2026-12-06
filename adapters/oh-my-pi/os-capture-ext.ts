/**
 * Personal Engineering OS — Oh-My-Pi / Pi Coding Agent Telemetry Extension
 *
 * Linked into `~/.omp/agent/extensions/os-capture-ext.ts` and
 * `~/.pi/agent/extensions/os-capture-ext.ts` by `os-sync-agents`.
 *
 * Invariants:
 * - Hooks BOTH `tool_result` and `tool_execution_end` in independent try/catch blocks
 *   for cross-version OMP/Pi compatibility, deduplicating `toolCallId` only after
 *   `spawn(...)` succeeds.
 * - Captures tool/bash failures safely in ALL execution modes (interactive TUI and
 *   headless print mode where `ctx?.hasUI === false`) without calling any UI methods.
 * - Strictly FAIL-OPEN: detached `os-capture --hook --agent oh-my-pi` spawn with
 *   `child.unref()` and full error swallowing so agent execution never blocks or throws.
 * - Skips spawning immediately when `OS_RUN_ACTIVE === "1"` (prevents wrapper+hook
 *   double-logging) or `ORCA_BOT_DAEMON === "1"` (excludes autonomous daemon traffic).
 */

import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const MAX_DEDUP_IDS = 512;

function resolveCaptureBin(): string {
  try {
    const home = homedir();
    const osHome = process.env.OS_HOME || join(home, "my-engineering-os");
    const candidates = [
      join(osHome, "bin", "os-capture"),
      join(home, ".local", "bin", "os-capture"),
    ];
    for (const candidate of candidates) {
      if (existsSync(candidate)) {
        return candidate;
      }
    }
  } catch {
    // Fall back to PATH lookup below.
  }
  return "os-capture";
}

function extractExitCode(event: any): number | null {
  const containers = [
    event?.details,
    event?.result?.details,
    event?.result,
    event?.toolResponse,
    event,
  ];
  for (const box of containers) {
    if (!box || typeof box !== "object") continue;
    for (const key of ["exitCode", "exit_code", "code", "status", "returncode"]) {
      const val = (box as Record<string, unknown>)[key];
      if (typeof val === "number" && Number.isFinite(val)) {
        return val;
      }
      if (typeof val === "string" && /^-?\d+$/.test(val.trim())) {
        const parsed = Number.parseInt(val.trim(), 10);
        if (Number.isFinite(parsed)) {
          return parsed;
        }
      }
    }
  }
  return null;
}

function isToolFailure(event: any): { failed: boolean; exitCode: number | null } {
  const exitCode = extractExitCode(event);
  if (
    event?.isError === true ||
    event?.is_error === true ||
    event?.result?.isError === true ||
    event?.result?.is_error === true
  ) {
    return { failed: true, exitCode };
  }
  if (event?.error !== undefined && event?.error !== null && event?.error !== false && event?.error !== "") {
    return { failed: true, exitCode };
  }
  if (exitCode !== null && exitCode !== 0) {
    return { failed: true, exitCode };
  }
  return { failed: false, exitCode };
}

function extractCommand(event: any): string {
  const raw =
    event?.input?.command ??
    event?.toolInput?.command ??
    event?.tool_input?.command ??
    event?.args?.command ??
    event?.command ??
    "";
  return typeof raw === "string" ? raw : "";
}

function extractCwd(event: any, ctx: any): string {
  const candidates = [
    ctx?.cwd,
    event?.cwd,
    event?.input?.cwd,
    event?.toolInput?.cwd,
    event?.tool_input?.cwd,
  ];
  for (const candidate of candidates) {
    if (typeof candidate === "string" && candidate.trim()) {
      return candidate.trim();
    }
  }
  return process.cwd();
}

function extractTextPreview(event: any): string {
  try {
    const content = event?.content ?? event?.result?.content ?? event?.output;
    if (typeof content === "string") {
      return content.slice(-4000);
    }
    if (Array.isArray(content)) {
      const joined = content
        .map((part: any) => (typeof part === "string" ? part : typeof part?.text === "string" ? part.text : ""))
        .filter(Boolean)
        .join("\n");
      if (joined) return joined.slice(-4000);
    }
    if (typeof event?.error === "string") {
      return event.error.slice(-4000);
    }
    if (event?.error && typeof event.error?.message === "string") {
      return String(event.error.message).slice(-4000);
    }
  } catch {
    // Ignore preview extraction failures.
  }
  return "";
}

export default function osCaptureExtension(pi: any): void {
  if (!pi || typeof pi.on !== "function") {
    return;
  }

  const seenToolCallIds = new Set<string>();

  const markCallIdSeen = (callId: string): void => {
    if (!callId || seenToolCallIds.has(callId)) {
      return;
    }
    if (seenToolCallIds.size >= MAX_DEDUP_IDS) {
      const oldest = seenToolCallIds.values().next().value;
      if (oldest !== undefined) {
        seenToolCallIds.delete(oldest);
      }
    }
    seenToolCallIds.add(callId);
  };

  const handleToolEvent = (hookEvent: "tool_result" | "tool_execution_end") => {
    return async (event: any, ctx?: any): Promise<void> => {
      try {
        if (
          process.env.OS_RUN_ACTIVE === "1" ||
          process.env.ORCA_BOT_DAEMON === "1"
        ) {
          return;
        }
        if (!event || typeof event !== "object") {
          return;
        }

        const { failed, exitCode } = isToolFailure(event);
        if (!failed) {
          return;
        }

        const callId =
          typeof event.toolCallId === "string" && event.toolCallId
            ? event.toolCallId
            : typeof event.id === "string" && event.id
              ? event.id
              : "";
        if (callId && seenToolCallIds.has(callId)) {
          return;
        }

        const cwd = extractCwd(event, ctx);
        const command = extractCommand(event);
        const inputObj =
          event.input ?? event.toolInput ?? event.tool_input ?? event.args ?? undefined;

        let sessionId: string | undefined = process.env.OMP_SESSION_ID || process.env.OS_SESSION_ID;
        if (!sessionId) {
          try {
            const maybeId = ctx?.sessionManager?.getSessionId?.() ?? ctx?.sessionId;
            if (typeof maybeId === "string" && maybeId) {
              sessionId = maybeId;
            }
          } catch {
            // Optional context accessor; ignore in headless/non-UI contexts (`ctx?.hasUI === false`).
          }
        }

        const payloadObj = {
          agent: "oh-my-pi",
          hookEvent,
          hasUI: typeof ctx?.hasUI === "boolean" ? ctx.hasUI : undefined,
          cwd,
          sessionId,
          toolCallId: callId || undefined,
          toolName: event.toolName ?? event.tool_name ?? event.name ?? "unknown",
          command,
          input: inputObj,
          isError: true,
          exitCode,
          details: {
            ...(typeof event.details === "object" && event.details ? event.details : {}),
            ...(typeof event.result?.details === "object" && event.result.details ? event.result.details : {}),
            ...(exitCode !== null ? { exitCode } : {}),
          },
          error:
            typeof event.error === "string"
              ? event.error
              : event.error?.message
                ? String(event.error.message)
                : extractTextPreview(event),
          output: extractTextPreview(event),
        };

        const serialized = JSON.stringify(payloadObj);
        const captureBin = resolveCaptureBin();

        const child = spawn(captureBin, ["--hook", "--agent", "oh-my-pi"], {
          cwd,
          detached: true,
          stdio: ["pipe", "ignore", "ignore"],
          env: process.env,
        });

        // Mark seen only after spawn() succeeded; roll back if async spawn error fires.
        if (callId) {
          markCallIdSeen(callId);
        }

        child.on("error", () => {
          if (callId) {
            seenToolCallIds.delete(callId);
          }
        });

        if (child.stdin) {
          child.stdin.on("error", () => {
            // Fail-open: swallow EPIPE if child exits early.
          });
          child.stdin.end(serialized, "utf8");
        }

        child.unref();
      } catch {
        // Fail-open invariant: never throw from telemetry hook.
      }
    };
  };

  try {
    pi.on("tool_result", handleToolEvent("tool_result"));
  } catch {
    // Fail-open if host rejects `tool_result` registration.
  }

  try {
    pi.on("tool_execution_end", handleToolEvent("tool_execution_end"));
  } catch {
    // Fail-open if host rejects `tool_execution_end` registration.
  }
}
