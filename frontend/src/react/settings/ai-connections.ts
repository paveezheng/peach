import { t } from '../../i18n';
import type { AIEffort, AITask, ModelChoices } from './use-ai-models';

export const AI_CONNECTIONS_URL = '/api/ai-library/connections';
export { AI_CONNECTIONS_KEY } from './use-ai-models';

export type OAuthStatus = 'disconnected' | 'pending' | 'connected' | 'permission_required' | 'error';

export interface AIConnection extends ModelChoices {
  id: string;
  label: string;
  model: string;
  configured: boolean;
  host?: string;
  base_url?: string;
  default_base_url?: string;
  key_url?: string;
  status?: OAuthStatus;
  transfer_only?: boolean;
  manage?: boolean;
  manage_nas?: boolean;
  pairable?: boolean;
  open_mode?: boolean;
  share_with_lan?: boolean;
  sharing_off?: boolean;
  error?: string;
  email?: string;
  custom?: boolean;
  protocol?: 'openai' | 'anthropic';
  manual_model?: boolean;
  suggested_models?: Record<AITask, string[]>;
}

export interface TaskProfile { provider: string; model: string; effort: AIEffort }

export interface AIConnections {
  providers: AIConnection[];
  task_profiles?: Partial<Record<AITask, Partial<TaskProfile>>>;
  settings_editable: boolean;
}

export function aiConnectionLabel(row: Pick<AIConnection, 'id' | 'label'>) {
  if (row.id === 'openai') return t('settings:aiLibrary.openaiKeyLabel');
  if (row.id === 'openai-oauth') return t('settings:aiLibrary.openaiOAuthLabel');
  return row.label;
}
