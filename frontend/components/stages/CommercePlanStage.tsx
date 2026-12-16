'use client';

import { useEffect, useRef, useState } from 'react';
import type { StageViewProps } from './types';
import StageActions from './StageActions';
import StageProgress from './StageProgress';
import { assetUrl } from './utils';
import ProductBriefEditor from './ProductBriefEditor';
import { IMAGE_LAYOUTS, IMAGE_FONT_STYLES } from '@/lib/imageDesign';

const labels: Record<string, string> = { product_name: '商品名称', specifications: '规格与外观', selling_points: '已确认卖点', audience: '目标人群与用途', detail_features: '可展示细节', specifications_table: '规格明细', channel: '使用位置', production_mode: '制作方式', platform: '投放平台', duration: '目标时长', video_format: '视频表现形式', call_to_action: '结尾行动引导', audio_mode: '配音方式', voice: '旁白声音', subtitles: '字幕', music: '背景音乐' };
const modes: Record<string, string> = { mixed: '原图排版＋1张AI场景图', original: '全部使用原图排版', ai: '逐张AI场景生成' };

/** 电商图片资料及策划专用界面，不呈现剧集、镜头时长和运镜。 */
export default function CommercePlanStage({ stage, state, sessionId, onSessionUpdate, onConfirm, onIntervene, onRegenerate, showConfirm, isRunning, hasNextStageStarted }: StageViewProps) {
  const data = state.artifact || {};
  const isBrief = stage?.options?.commerce_view === 'brief';
  const [editing, setEditing] = useState(false);
  const [briefEditing, setBriefEditing] = useState(false);
  const [draft, setDraft] = useState<any[]>([]);
  const [previewAttempt, setPreviewAttempt] = useState(0);
  const [preview, setPreview] = useState<{ url: string; status: 'loaded' | 'error' }>({ url: '', status: 'error' });
  const imageRef = useRef<HTMLImageElement>(null);
  const previewBase = assetUrl(data.reference_image || '');
  const previewUrl = previewBase ? previewBase + (previewAttempt ? `${previewBase.includes('?') ? '&' : '?'}preview_retry=${previewAttempt}` : '') : '';
  const previewStatus = preview.url === previewUrl ? preview.status : 'loading';
  const previewReady = Boolean(previewUrl) && previewStatus === 'loaded';
  useEffect(() => {
    const image = imageRef.current;
    // 缓存图片可能在事件绑定前就加载完成，仍需正确开放确认操作。
    if (image?.complete) setPreview({ url: previewUrl, status: image.naturalWidth > 0 ? 'loaded' : 'error' });
  }, [previewUrl]);
  const episodes: any[] = editing ? draft : data.episodes || [];
  const startEdit = () => { setDraft(JSON.parse(JSON.stringify(data.episodes || []))); setEditing(true); };
  const update = (ep: number, index: number, key: string, value: any) => setDraft(previous => previous.map((group, i) => i !== ep ? group : ({ ...group, segments: group.segments.map((item: any, j: number) => j === index ? { ...item, [key]: value } : item) })));
  return <div className="flex h-full flex-col overflow-hidden">
    {briefEditing && <ProductBriefEditor sessionId={sessionId} onClose={() => setBriefEditing(false)} onSaved={snapshot => { onSessionUpdate?.(snapshot); setBriefEditing(false); }} />}
    <div className="flex-1 overflow-auto p-6 space-y-6">
      <div><h2 className="text-xl font-semibold">{stage?.name}</h2><p className="mt-2 text-sm text-neutral-500">{isBrief ? stage?.options?.commerce_video ? '请核对商品实图、真实卖点、平台、时长和配音方式，确认后开始视频方案策划。这一步不调用生成模型。' : '请核对商品实图、规格与已确认卖点，确认后开始图片策划。这一步展示上传的实图，尚未生成新图片。' : stage?.description}</p></div>
      {(state.status === 'running' || state.error) && <StageProgress message={state.error || state.progressMessage} progress={state.progress} />}
      {isBrief ? <div className="grid gap-6 lg:grid-cols-2">
        <div className="relative self-start overflow-hidden rounded-2xl border border-neutral-200 bg-neutral-50">
          {previewUrl && <img ref={imageRef} key={previewUrl} src={previewUrl} alt="上传的商品实图"
            onLoad={event => setPreview({ url: previewUrl, status: event.currentTarget.naturalWidth > 0 ? 'loaded' : 'error' })}
            onError={() => setPreview({ url: previewUrl, status: 'error' })}
            className={`h-72 sm:h-80 w-full object-contain ${previewReady ? '' : 'opacity-0'}`} />}
          {!previewReady && <div className={`${previewUrl ? 'absolute inset-0' : 'h-72 sm:h-80'} flex flex-col items-center justify-center gap-3 px-6 text-center text-sm text-neutral-500`}>
            {previewUrl && previewStatus === 'loading' ? <p role="status">正在加载商品实图…</p> : <>
              <p role="alert">{previewUrl ? '商品实图未能加载，请重试；预览成功后才能确认资料。' : '暂未读取到商品实图，请检查上传资料后重试。'}</p>
              {previewUrl && <button type="button" className="rounded-lg border border-neutral-300 bg-white px-4 py-2 text-neutral-800" onClick={() => setPreviewAttempt(value => value + 1)}>重新加载实图</button>}
            </>}
          </div>}
        </div>
        <div className="rounded-2xl border border-neutral-200 p-5 space-y-4">
          {Object.entries(data.brief_values || {}).filter(([, value]) => value).map(([key, value]) => <div key={key}><div className="text-xs text-neutral-500">{labels[key] || key}</div><p className="mt-1 text-sm whitespace-pre-wrap">{key === 'production_mode' ? modes[String(value)] : String(value)}</p></div>)}
          <p className="text-xs leading-relaxed text-neutral-500">{data.note}</p>
          {data.original_text && <details className="text-sm"><summary className="cursor-pointer text-neutral-500">查看完整商品资料与补充要求</summary><p className="mt-3 whitespace-pre-wrap leading-relaxed">{data.original_text}</p></details>}
        </div>
      </div> : <>
        {!!episodes.length && !isRunning && <div className="flex gap-2">{editing ? <><button className="rounded-lg bg-neutral-900 px-4 py-2 text-sm text-white" onClick={() => { onIntervene({ modified_storyboard: draft }); setEditing(false); }}>保存策划</button><button className="px-4 py-2 text-sm" onClick={() => setEditing(false)}>取消</button></> : <button className="rounded-lg border border-neutral-200 px-4 py-2 text-sm" onClick={startEdit}>编辑标题、卖点与构图</button>}</div>}
        {hasNextStageStarted && <p className="text-xs text-neutral-500">保存策划后，成图阶段将重新待制作；合格的AI基础图在构图未变时会复用，修改文字不会再次生图。</p>}
        {episodes.map((group, ep) => <section key={group.episode_number} className="space-y-4">
          <h3 className="font-semibold">第 {group.episode_number} 组 · {group.episode_title}</h3>
          <div className="grid gap-4 xl:grid-cols-3">{group.segments.map((item: any, index: number) => <article key={item.segment_id} className="rounded-2xl border border-neutral-200 bg-white p-5 space-y-4">
            <div className="flex items-center justify-between"><strong className="text-sm">{index + 1} · {item.role}</strong><span className="rounded-full bg-neutral-100 px-2 py-1 text-xs">{item.render_mode === 'ai' ? 'AI场景生成＋文字排版' : '保留原图＋文字排版'}</span></div>
            {editing ? <div className="grid grid-cols-2 gap-2">{[{ key: 'layout', label: '文字位置', options: IMAGE_LAYOUTS }, { key: 'font_style', label: '字体风格', options: IMAGE_FONT_STYLES }].map(field => <label key={field.key} className="text-xs text-neutral-500">{field.label}<select className="mt-2 w-full rounded-lg border border-neutral-200 p-2 text-neutral-800" value={item.design?.[field.key] || field.options[0].id} onChange={event => update(ep, index, 'design', { ...item.design, [field.key]: event.target.value })}>{field.options.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}</select></label>)}</div> : <p className="text-xs text-neutral-500">{IMAGE_LAYOUTS.find(option => option.id === item.design?.layout)?.label || '左上留白'} · {IMAGE_FONT_STYLES.find(option => option.id === item.design?.font_style)?.label || '雅致衬线'}</p>}
            {['title', 'body', 'visual_prompt'].map(key => <label key={key} className="block text-xs text-neutral-500">{{ title: '主标题', body: '已确认文案', visual_prompt: item.render_mode === 'ai' ? '场景构图要求' : '构图参考（原图模式保留原照片）' }[key]}{editing ? <textarea className="mt-2 min-h-20 w-full rounded-lg border border-neutral-200 p-2 text-sm text-neutral-800" value={item[key] || ''} onChange={event => update(ep, index, key, event.target.value)} /> : <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-neutral-700">{item[key] || '未提供，留空'}</p>}</label>)}
          </article>)}</div>
        </section>)}
      </>}
    </div>
    <StageActions status={state.status} stageId={stage?.id} stageType="custom" onEdit={isBrief ? () => setBriefEditing(true) : undefined} editLabel="修改资料" onConfirm={() => { if (!isBrief || previewReady) onConfirm(); }} onRegenerate={isBrief || hasNextStageStarted ? undefined : onRegenerate} showConfirm={showConfirm && !editing && !briefEditing} isRunning={isRunning} hasNextStageStarted={hasNextStageStarted}
      confirmDisabled={isBrief && !previewReady} confirmDisabledReason="请先等待商品实图加载成功，再核对并确认资料" confirmLabel={isBrief ? '资料无误，开始策划' : '确认并继续'} />
  </div>;
}
