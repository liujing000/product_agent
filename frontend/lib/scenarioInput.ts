import type { Scenario } from './workflowApi';

export function visibleScenarios(scenarios: Scenario[]): Scenario[] {
  return scenarios.filter(scenario => !scenario.ui?.hidden);
}

export function initialScenario(scenarios: Scenario[], stored: string, defaultId: string): Scenario | undefined {
  const visible = visibleScenarios(scenarios);
  return visible.find(scenario => scenario.id === stored)
    || visible.find(scenario => scenario.id === defaultId)
    || visible[0];
}

export function composeScenarioIdea(scenario: Scenario | undefined, values: Record<string, string>, requirements: string): string {
  const facts = (scenario?.ui?.brief_fields || [])
    .filter(field => values[field.id]?.trim())
    .map(field => `${field.label}：${field.options?.find(option => option.value === values[field.id])?.label || values[field.id].trim()}`);
  return [
    facts.length ? `【${scenario?.ui?.brief_title || '资料'}】\n${facts.join('\n')}` : '',
    requirements.trim() ? `【${scenario?.ui?.requirements_label || '创作要求'}】\n${requirements.trim()}` : '',
    scenario?.ui?.brief_intro,
  ].filter(Boolean).join('\n\n');
}
