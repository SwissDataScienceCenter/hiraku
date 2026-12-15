const KNOWN_AGENTS: Record<string, string> = {
  opencode: "OpenCode",
  codex: "Codex",
  claude: "Claude Code",
  antigravity: "Google Antigravity",
  cursor: "Cursor",
  "deepseek-harness": "DeepSeek Harness",
  "kimi-code": "Kimi Code",
  "minimax-code": "MiniMax Code",
  zcode: "ZCode",
  pi: "Pi",
  "oh-my-pi": "oh-my-pi",
  "devin-cli": "Devin CLI",
  "grok-build": "Grok Build",
  fx: "fx",
};

export function agentName(id: string) {
  return KNOWN_AGENTS[id] ?? id.split(/[._-]+/).map((part) =>
    part ? part[0].toUpperCase() + part.slice(1) : "",
  ).join(" ");
}
