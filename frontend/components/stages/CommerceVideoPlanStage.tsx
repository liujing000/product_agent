'use client';
import { useState } from 'react';
import type { StageViewProps } from './types';
import StageActions from './StageActions';
import StageProgress from './StageProgress';

/** 视频方案和镜头设计共享编辑结构，后端重新检查旁白，不重复策划。 */
export default function CommerceVideoPlanStage({ stage, state, onConfirm, onIntervene, onRegenerate, showConfirm, isRunning, hasNextStageStarted }: StageViewProps) {
  const data = state.artifact || {};
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<any[]>([]);
  const episodes = editing ? draft : data.episodes || [];
  const issues: string[] = data.validation_errors || [];
  // 本次检查的结果优先于上一次请求遗留的错误。
  const errorMessage = state.status === 'running' ? '' : state.status === 'error' && state.error ? state.error : issues.length > 0 ? issues.join('\n') : state.error;
  const update = (ep: number, index: number, key: string, value: string) => setDraft(previous => previous.map((group, i) => i !== ep ? group : ({ ...group,
    segments: group.segments.map((segment: any, j: number) => j === index ? { ...segment, [key]: value } : segment) })));
  return <div className="flex h-full min-h-0 flex-col">
    <div className="flex-1 overflow-y-auto p-6 space-y-6 pb-16">
      <div><h2 className="text-xl font-semibold">{stage?.name}</h2><p className="mt-2 text-sm leading-relaxed text-neutral-500">{stage?.description}</p></div>
      {state.status === 'running' && <StageProgress progress={state.progress} message={state.progressMessage} />}
      {errorMessage && <div role="alert" className="rounded-xl border border-neutral-300 bg-neutral-50 p-4 text-sm whitespace-pre-wrap">{errorMessage}<p className="mt-2">可编辑现有方案后保存；保存仅检查方案及配音，不重新调用策划或生图。</p>{episodes.length > 0 && !isRunning && <button className="mt-3 rounded-lg border border-neutral-300 bg-white px-3 py-2" onClick={() => onIntervene({ modified_video_plan: data.episodes })}>按当前方案重新检查</button>}</div>}
      {episodes.length > 0 && !isRunning && <div className="flex gap-3">{editing ? <><button className="rounded-lg bg-neutral-900 px-4 py-2 text-sm text-white" onClick={() => { onIntervene({ modified_video_plan: draft }); setEditing(false); }}>保存并检查配音时长</button><button className="px-4 py-2 text-sm" onClick={() => setEditing(false)}>取消</button></> : <button className="rounded-lg border border-neutral-300 px-4 py-2 text-sm" onClick={() => { setDraft(JSON.parse(JSON.stringify(data.episodes))); setEditing(true); }}>编辑镜头与旁白</button>}</div>}
      {hasNextStageStarted && <p className="text-xs text-neutral-500">修改方案会使后续画面、视频和成片待重新检查；素材按内容复用，不覆盖历史文件。</p>}
      {episodes.map((episode: any, ep: number) => <section key={ep} className="space-y-4">
        <div className="flex flex-wrap gap-3 items-center"><h3 className="font-semibold">视频版本 {ep+1} · {episode.episode_title}</h3><span className="text-xs text-neutral-500">{episode.segments?.length || 0} 个镜头 · 总时长 {(episode.segments || []).reduce((sum: number, s: any) => sum + (s.total_duration || s.duration || 0), 0)} 秒</span></div>
        {(episode.segments || []).map((seg: any, index: number) => <article key={index} className="rounded-xl border border-neutral-200 bg-white p-5 space-y-4">
          <div className="flex justify-between text-sm"><strong>镜头 {index+1} · {seg.purpose}</strong><span>{seg.total_duration || seg.duration || '待校验'} 秒</span></div>
          <p className="text-xs text-neutral-500">{seg.frame_mode === 'source' ? '复用商品实图，只制作动态镜头' : '按需制作AI首帧'} · {seg.audio_path ? `旁白实测 ${Number(seg.audio_duration).toFixed(1)} 秒` : '配音以校验结果为准'}</p>
          {(['purpose', 'narration', 'visual_prompt', 'motion'] as const).map(key => <label key={key} className="block text-xs text-neutral-500">{{purpose:'表达目的与卖点依据',narration:'旁白／字幕文案',visual_prompt:'静态首帧构图',motion:'动作与运镜'}[key]}{editing ? <textarea className="mt-2 min-h-16 w-full rounded-lg border border-neutral-200 p-3 text-sm text-neutral-800" value={seg[key] || ''} onChange={event => update(ep, index, key, event.target.value)} /> : <p className="mt-2 text-sm whitespace-pre-wrap leading-relaxed text-neutral-800">{seg[key] || '无'}</p>}</label>)}
          {editing && <label className="block text-xs text-neutral-500">首帧制作方式<select className="ml-3 rounded-lg border p-2 text-neutral-800" value={seg.frame_mode || 'ai'} onChange={event => update(ep, index, 'frame_mode', event.target.value)}><option value="source">复用实图（保留原有环境）</option><option value="ai">AI布景（需一致性验收）</option></select></label>}
        </article>)}
      </section>)}
      {data.note && <p className="text-xs text-neutral-500">{data.note}</p>}
    </div>
    <StageActions stageId={stage?.id} stageType="custom" status={state.status} onConfirm={onConfirm} onRegenerate={hasNextStageStarted || issues.length > 0 ? undefined : stage?.options?.commerce_video_view === 'plan' ? () => onIntervene({ replan_video: true }) : onRegenerate}
      showConfirm={showConfirm && !editing} confirmDisabled={data.ready_for_confirmation === false} confirmDisabledReason="请先解决方案或配音校验问题" isRunning={isRunning} />
  </div>;
}
