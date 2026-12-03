/** Props of an agent-specific settings panel shown in the settings drawer (above the JSON editor). */
export interface AgentSettingsPanelProps {
  /** The agent's `settings` JSON as currently edited (keys missing here use the agent's defaults on the server). */
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
  readOnly: boolean;
}
