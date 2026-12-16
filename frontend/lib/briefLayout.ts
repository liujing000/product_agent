import type { ScenarioUi } from './workflowApi';

type Field = NonNullable<ScenarioUi['brief_fields']>[number];
const presentation = new Set(['platform', 'duration', 'video_format', 'call_to_action', 'channel', 'production_mode']);
const sound = new Set(['audio_mode', 'voice', 'subtitles', 'music']);

/** 未知场景字段仍归入商品资料，避免分组时丢失自定义输入。 */
export function groupBriefFields(fields: Field[] = []) {
  return {
    product: fields.filter(field => !presentation.has(field.id) && !sound.has(field.id)),
    presentation: fields.filter(field => presentation.has(field.id)),
    sound: fields.filter(field => sound.has(field.id)),
  };
}
