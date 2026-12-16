'use client';

import React, { useState, useRef, useEffect } from 'react';
import { Image as ImageIcon, RefreshCw, ChevronLeft, ChevronRight, Loader, AlertCircle, ZoomIn, ImagePlus, Edit2, Save, X, Upload, Download } from 'lucide-react';
import type { StageViewProps } from './types';
import { assetUrl, assetVersionLabel } from './utils';
import { uploadArtifactImage, getProjectStatus } from '@/lib/workflowApi';
import StageActions from './StageActions';
import StageProgress from './StageProgress';
import { imageWorkflowProgress } from '@/lib/imageWorkflowCopy';
import ImageLightbox from './ImageLightbox';
import { IMAGE_LAYOUTS, IMAGE_FONT_STYLES } from '@/lib/imageDesign';

/* ─── 类型 ─── */
interface SceneItem {
  id: string;             // shot_001_01, shot_001_02, ...
  name: string;           // 场景1-镜头1
  index?: number;         // 全局编号
  description: string;    // 视觉提示词
  selected: string;       // 当前选中的文件路径
  versions: string[];     // 所有历史版本路径
  transfer_phase?: string;
  preview_url?: string;
  retry_action?: 'download' | 'review' | '';
  delivery_error?: string;
  accepted_versions?: string[];
  evaluation?: { hard_failures?: string[]; issues?: string[] };
  render_mode?: 'original' | 'ai';
  title?: string;
  body?: string;
  design?: { layout: string; font_style: string };
  status?: 'pending' | 'done' | 'failed' | 'running';
  last_frame?: string;
}

function CaptionEditor({ scene, sessionId, onSaved }: { scene: SceneItem; sessionId: string; onSaved: (scenes: SceneItem[]) => void }) {
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState(scene.title || '');
  const [body, setBody] = useState(scene.body || '');
  const [design, setDesign] = useState(scene.design || { layout: 'top_left', font_style: 'editorial' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const save = async () => {
    setBusy(true); setError('');
    try {
      const response = await fetch(`/api/project/${sessionId}/images/${scene.id}/layout`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, body, design }) });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || '文案排版失败');
      onSaved(result.artifact.scenes);
      setOpen(false);
    } catch (reason) { setError(reason instanceof Error ? reason.message : '保存失败'); }
    finally { setBusy(false); }
  };
  return <div className="mt-2 rounded-xl border border-neutral-200 p-3 text-xs">
    <button disabled={busy} className="text-neutral-700" onClick={() => { setTitle(scene.title || ''); setBody(scene.body || ''); setDesign(scene.design || { layout: 'top_left', font_style: 'editorial' }); setOpen(!open); }}>修改文案与版式 · 无需重新生图</button>
    {open && <div className="mt-3 grid grid-cols-2 gap-3"><label>文字位置<select className="mt-1 w-full rounded-lg border border-neutral-200 p-2" value={design.layout} onChange={event => setDesign({ ...design, layout: event.target.value })}>{IMAGE_LAYOUTS.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}</select></label><label>字体风格<select className="mt-1 w-full rounded-lg border border-neutral-200 p-2" value={design.font_style} onChange={event => setDesign({ ...design, font_style: event.target.value })}>{IMAGE_FONT_STYLES.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}</select></label></div>}
    {open && <div className="mt-3 space-y-3"><label className="block">主标题<input maxLength={160} className="mt-1 w-full rounded-lg border border-neutral-200 p-2" value={title} onChange={event => setTitle(event.target.value)} /></label><label className="block">已确认卖点或参数<textarea maxLength={1000} className="mt-1 min-h-20 w-full rounded-lg border border-neutral-200 p-2" value={body} onChange={event => setBody(event.target.value)} /></label><p className="text-neutral-500">只填写你能确认的商品事实。修改后直接生成新的排版版本。</p><button disabled={busy} onClick={() => void save()} className="rounded-lg bg-neutral-900 px-3 py-2 text-white disabled:opacity-40">{busy ? '排版中…' : '保存文案并排版'}</button></div>}
    {error && <p role="alert" className="mt-2 text-red-600">{error}</p>}
  </div>;
}

/* ─── 水平滚动图片画廊 ─── */
function ImageGallery({
  versions,
  selected,
  onSelect,
  showPlaceholder,
  acceptedVersions,
  renderMode,
}: {
  versions: string[];
  selected: string;
  onSelect: (path: string) => void;
  showPlaceholder?: boolean;
  acceptedVersions?: string[];
  renderMode?: string;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null);

  const scroll = (dir: 'left' | 'right') => {
    if (!scrollRef.current) return;
    scrollRef.current.scrollBy({ left: dir === 'left' ? -260 : 260, behavior: 'smooth' });
  };

  if (!versions.length) {
    return (
      <div className="flex items-center justify-center h-full text-gray-400 text-xs">
        暂无图片
      </div>
    );
  }

  return (
    <div className="relative group">
      {versions.length > 1 && (
        <>
          <button
            onClick={() => scroll('left')}
            className="absolute left-0 top-1/2 -translate-y-1/2 z-10 w-7 h-7 rounded-full bg-white/90 shadow border border-gray-200 flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity"
          >
            <ChevronLeft className="w-4 h-4 text-gray-600" />
          </button>
          <button
            onClick={() => scroll('right')}
            className="absolute right-0 top-1/2 -translate-y-1/2 z-10 w-7 h-7 rounded-full bg-white/90 shadow border border-gray-200 flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity"
          >
            <ChevronRight className="w-4 h-4 text-gray-600" />
          </button>
        </>
      )}
      <div
        ref={scrollRef}
        className="flex gap-3 overflow-x-auto scrollbar-hide py-1 px-1"
        style={{ scrollbarWidth: 'none' }}
      >
        {versions.map((path, i) => {
          const isSelected = path === selected;
          return (
            <div
              key={path}
              onClick={() => { if (!acceptedVersions || acceptedVersions.includes(path)) onSelect(path); }}
              className={`flex-shrink-0 cursor-pointer rounded-lg overflow-hidden transition-all ${
                isSelected
                  ? 'ring-3 ring-neutral-900 shadow-lg shadow-black/15'
                  : 'ring-1 ring-gray-200 hover:ring-gray-300 hover:shadow-md'
              }`}
            >
              <div className="relative group/img">
                <img
                  src={assetUrl(path)}
                  alt={`v${i + 1}`}
                  className={renderMode ? 'h-48 sm:h-64 w-auto object-contain' : 'h-32 w-auto object-cover'}
                  onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
                />
                <button
                  onClick={(e) => { e.stopPropagation(); setLightboxIndex(i); }}
                  className="absolute top-1 right-1 w-6 h-6 rounded-full bg-black/40 flex items-center justify-center opacity-0 group-hover/img:opacity-100 transition-opacity hover:bg-black/60"
                  title="放大查看"
                >
                  <ZoomIn className="w-3 h-3 text-white" />
                </button>
              </div>
              <div className={`text-center text-[10px] py-0.5 ${
                isSelected ? 'bg-neutral-900 text-white font-medium' : 'bg-gray-50 text-gray-400'
              }`}>
                {renderMode === 'original' && !path.includes('_upload') ? `原图排版: v${i + 1}` : assetVersionLabel(path, i)}{acceptedVersions && !acceptedVersions.includes(path) ? ' · 未通过' : ''}
              </div>
            </div>
          );
        })}
        {showPlaceholder && (
          <div className="flex-shrink-0 flex items-center justify-center h-32 aspect-video bg-gray-50 rounded-lg border border-dashed border-gray-200">
            <div className="flex items-center gap-2 text-gray-400 text-xs">
              <Loader className="w-4 h-4 animate-spin" />
              <span>生成中...</span>
            </div>
          </div>
        )}
      </div>
      {lightboxIndex !== null && (
        <ImageLightbox
          images={versions}
          initialIndex={lightboxIndex}
          onClose={() => setLightboxIndex(null)}
        />
      )}
    </div>
  );
}

/* ─── 场景行 ─── */
function SceneRow({
  scene,
  canEdit,
  editDesc,
  onDescChange,
  onRegenerate,
  onSelectVersion,
  onSavePrompt,
  isStageRunning,
  isRegenerating,
  isEditing,
  onToggleEdit,
  getSelected,
  allowMissingGenerate,
  onCancelEdit,
  onUploadImage,
  isUploading,
}: {
  scene: SceneItem;
  canEdit: boolean;
  editDesc: string;
  onDescChange: (val: string) => void;
  onRegenerate: () => void;
  onSelectVersion: (path: string) => void;
  onSavePrompt: () => void;
  isStageRunning?: boolean;
  isRegenerating?: boolean;
  isEditing?: boolean;
  onToggleEdit?: () => void;
  getSelected: (scene: SceneItem) => string;
  allowMissingGenerate?: boolean;
  onCancelEdit?: () => void;
  onUploadImage: (file: File) => void;
  isUploading?: boolean;
}) {
  const isRunning = scene.status === 'running' || isRegenerating;
  const isPending = scene.status === 'pending';
  const isFailed = scene.status === 'failed' && !isRegenerating;
  const hasImage = Boolean(getSelected(scene)) || scene.versions.length > 0;
  const canGenerateMissing = Boolean(allowMissingGenerate) && !hasImage && !isRunning && !isRegenerating;
  const canShowRegenerate = !isRunning && !isPending && (hasImage || isFailed || canGenerateMissing);
  const hasChanges = editDesc !== scene.description;

  return (
    <div className={`flex flex-col xl:flex-row border rounded-xl overflow-hidden bg-white ${
      isFailed ? 'border-red-200' : 'border-gray-200'
    }`}>
      {/* 左侧: 提示词 */}
      <div className="w-full xl:w-80 xl:flex-shrink-0 p-4 border-b xl:border-b-0 xl:border-r border-gray-100 flex flex-col">
        <div className="flex items-center gap-2 mb-2">
          <span className="flex items-center justify-center h-6 px-1.5 rounded-full bg-neutral-100 text-neutral-700 text-[10px] font-bold flex-shrink-0 whitespace-nowrap">
            {scene.index ?? scene.id.replace('Scene_', '')}
          </span>
          <span className="text-sm font-semibold text-gray-800 truncate">{scene.name || (scene as any).title || `片段 ${scene.index}`}</span>
          {scene.render_mode && <span className="rounded bg-neutral-100 px-2 py-1 text-[10px] text-neutral-600">{scene.render_mode === 'original' ? '原图保真排版' : 'AI场景＋商品一致性验收'}</span>}
          {isPending && (
            <span className="text-[10px] bg-gray-50 text-gray-500 px-1.5 py-0.5 rounded">等待中</span>
          )}
          {isRunning && (
            <span className="inline-flex items-center gap-1 text-[10px] bg-amber-50 text-amber-600 px-1.5 py-0.5 rounded">
              <Loader className="w-2.5 h-2.5 animate-spin" />{scene.transfer_phase || '生成中'}
            </span>
          )}
          {isFailed && (
            <span className="text-[10px] bg-red-50 text-red-500 px-1.5 py-0.5 rounded">{scene.accepted_versions ? '待调整' : '失败'}</span>
          )}
          {isFailed && scene.accepted_versions && (
            <span className="text-xs text-neutral-600">{scene.evaluation?.hard_failures?.join('；') || '尚无通过验收的图片，请重新生成或上传确认过的素材。'}</span>
          )}
          {/* 编辑/保存按钮 */}
          {canEdit && !isStageRunning && (
            isEditing ? (
              <div className="ml-auto flex gap-1">
                <button
                  onClick={onCancelEdit}
                  className="flex items-center gap-1 px-2 py-1 rounded-lg text-xs font-medium text-gray-500 hover:bg-gray-100"
                >
                  <X className="w-3 h-3" />取消
                </button>
                <button
                  onClick={onSavePrompt}
                  disabled={!hasChanges}
                  className={`flex items-center gap-1 px-2 py-1 rounded-lg text-xs font-medium transition-colors ${
                    hasChanges
                      ? 'text-white bg-neutral-900 hover:bg-neutral-700'
                      : 'text-gray-400 bg-gray-100 cursor-not-allowed'
                  }`}
                >
                  <Save className="w-3 h-3" />
                  保存
                </button>
              </div>
            ) : (
              <button
                onClick={onToggleEdit}
                className="ml-auto flex items-center gap-1 px-2 py-1 rounded-lg text-xs font-medium text-neutral-900 bg-black/5 hover:bg-black/10 transition-colors"
              >
                <Edit2 className="w-3 h-3" />
                编辑
              </button>
            )
          )}
        </div>
        {scene.delivery_error && !isRunning && <p className="text-xs text-neutral-600 mb-2">{scene.delivery_error}</p>}
        {isEditing ? (
          <textarea
            value={editDesc}
            onChange={e => onDescChange(e.target.value)}
            rows={5}
            className="h-[120px] text-xs text-gray-600 bg-gray-50 border border-gray-200 rounded-lg p-2 resize-none focus:outline-none focus:ring-1 focus:ring-neutral-300"
          />
        ) : (
          <div className="h-[120px] overflow-y-auto pr-1 custom-scrollbar">
            <p className="text-xs text-gray-600 leading-relaxed whitespace-pre-wrap">{scene.description}</p>
          </div>
        )}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {getSelected(scene) && (
            <a href={assetUrl(getSelected(scene))} download={`${scene.id}.${getSelected(scene).split('.').pop() || 'png'}`}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-neutral-700 bg-neutral-100 hover:bg-neutral-200">
              <Download className="w-3 h-3" />下载所选图片
            </a>
          )}
          {canShowRegenerate && (
            <button
              onClick={onRegenerate}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
                isFailed
                  ? 'text-red-600 bg-red-50 hover:bg-red-100'
                  : 'text-neutral-700 bg-neutral-50 hover:bg-neutral-100'
              }`}
            >
              <RefreshCw className="w-3 h-3" />
              {scene.retry_action === 'download' ? '重试下载' : scene.retry_action === 'review' ? '重试验收' : isFailed ? '点击重试' : hasImage ? '重新生成' : '生成'}
            </button>
          )}
          <label className={`ml-auto inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
            isUploading
              ? 'text-gray-400 bg-gray-100 cursor-wait'
              : 'text-gray-600 bg-gray-100 hover:bg-gray-200 cursor-pointer'
          }`}>
            {isUploading ? <Loader className="w-3 h-3 animate-spin" /> : <Upload className="w-3 h-3" />}
            {isUploading ? '上传中...' : '上传照片'}
            <input
              type="file"
              accept="image/*"
              className="hidden"
              disabled={isUploading}
              onChange={e => {
                const file = e.target.files?.[0];
                e.currentTarget.value = '';
                if (file) onUploadImage(file);
              }}
            />
          </label>
        </div>
      </div>

      {/* 右侧: 图片画廊 / 占位 */}
      <div className="flex-1 min-w-0 p-3 flex items-center gap-3">
        {scene.preview_url && isRunning && (
          <div className="shrink-0 rounded-lg border border-neutral-200 overflow-hidden">
            <img src={scene.preview_url} alt="待验收预览" className="h-32 w-auto max-w-80 object-contain" />
            <p className="text-[10px] text-neutral-500 p-1">{scene.transfer_phase || '已生成，后台处理中'} · 待验收预览</p>
          </div>
        )}
        {scene.preview_url && isRunning && !hasImage ? null : isRunning && !hasImage ? (
          <div className="flex items-center justify-center h-32 aspect-video bg-gray-50 rounded-lg border border-dashed border-gray-200">
            <div className="flex items-center gap-2 text-gray-400 text-xs">
              <Loader className="w-4 h-4 animate-spin" />
              <span>正在生成...</span>
            </div>
          </div>
        ) : !hasImage ? (
          <div className="flex items-center justify-center h-32 aspect-video bg-gray-50/60 rounded-lg border border-dashed border-gray-200">
            <div className="flex flex-col items-center gap-1 text-gray-400 text-xs">
              {isFailed ? (
                <>
              <AlertCircle className="w-4 h-4" />
                  <span>生成失败</span>
                  {!isRunning && (
                    <button
                      onClick={onRegenerate}
                      disabled={isRegenerating}
                      className="mt-1 inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[10px] font-medium text-red-600 bg-red-50 hover:bg-red-100 transition-colors disabled:text-gray-400 disabled:bg-gray-100 disabled:cursor-not-allowed"
                    >
                      <RefreshCw className="w-2.5 h-2.5" />
                      {scene.retry_action === 'download' ? '重试下载' : scene.retry_action === 'review' ? '重试验收' : '点击重试'}
                    </button>
                  )}
                </>
              ) : (
                <>
                  <ImagePlus className="w-4 h-4" />
                  <span>{isPending ? '等待生成...' : '暂无图片'}</span>
                  {canGenerateMissing && (
                    <button
                      onClick={onRegenerate}
                      disabled={isRegenerating}
                      className="mt-1 inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[10px] font-medium text-neutral-700 bg-neutral-50 hover:bg-neutral-100 transition-colors disabled:text-gray-400 disabled:bg-gray-100 disabled:cursor-not-allowed"
                    >
                      <RefreshCw className="w-2.5 h-2.5" />
                      生成
                    </button>
                  )}
                </>
              )}
            </div>
          </div>
        ) : (
          <div className="relative w-full">
            <ImageGallery
              versions={scene.versions}
              selected={getSelected(scene)}
              onSelect={onSelectVersion}
              showPlaceholder={isRunning}
              acceptedVersions={scene.accepted_versions}
              renderMode={scene.render_mode}
            />
            {isFailed && (
              <button
                onClick={onRegenerate}
                className="absolute top-1 right-1 z-10 flex items-center gap-1 px-2 py-1 rounded-lg text-[10px] font-medium text-white bg-red-500/80 hover:bg-red-600 shadow transition-colors"
              >
                <RefreshCw className="w-2.5 h-2.5" />
                重试
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

/* ─── 主组件 ─── */
export default function ReferenceStage({ stage, state, sessionId, onConfirm, onIntervene, onRegenerate, onUpdateArtifact, onSessionUpdate, onSaveSelections, showConfirm, isRunning, hasPendingItems, hasNextStageStarted, scriptArtifact }: StageViewProps) {
  const imageWorkflow = Boolean(stage?.options?.image_workflow);
  const [editDescs, setEditDescs] = useState<Record<string, string>>({});
  const [selectedVersions, setSelectedVersions] = useState<Record<string, string>>({});
  const [regeneratingIds, setRegeneratingIds] = useState<Set<string>>(new Set());
  const regenerationStartCounts = useRef<Record<string, number>>({});
  const regenerationStartSelections = useRef<Record<string, string>>({});
  const [editingIds, setEditingIds] = useState<Set<string>>(new Set());
  const [savingIds, setSavingIds] = useState<Set<string>>(new Set());
  const [uploadingIds, setUploadingIds] = useState<Set<string>>(new Set());
  const [exportRatio, setExportRatio] = useState('');
  const [exportResolution, setExportResolution] = useState('1080P');
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState('');
  const [redesigning, setRedesigning] = useState(false);

  // 提取剧集标题映射
  const episodeTitleMap = React.useMemo(() => {
    const map: Record<number, string> = {};
    if (scriptArtifact?.episodes) {
      scriptArtifact.episodes.forEach((ep: any) => {
        // 关键修复：这里的字段名应该是 episode_number 和 act_title
        const epNum = ep.episode_number || ep.episode;
        const epTitle = ep.act_title || ep.title;
        if (epNum) {
          map[Number(epNum)] = epTitle || '';
        }
      });
    }
    return map;
  }, [scriptArtifact]);

  const getSelected = (scene: SceneItem) => {
    const path = selectedVersions[scene.id] || scene.selected;
    return !scene.accepted_versions || scene.accepted_versions.includes(path) ? path : '';
  };

  // 兼容旧格式: scene_images: {Scene_1: "path"} → scenes: [{id, ...}]
  const scenes: SceneItem[] = (() => {
    if (state.artifact?.scenes?.length) return state.artifact.scenes;
    if (state.artifact?.scene_images) {
      const si = state.artifact.scene_images as Record<string, string>;
      return Object.entries(si)
        .sort(([a], [b]) => {
          const na = parseInt(a.replace(/\D/g, '')) || 0;
          const nb = parseInt(b.replace(/\D/g, '')) || 0;
          return na - nb;
        })
        .map(([id, path]) => ({
          id,
          name: `场景 ${id.replace('Scene_', '')}`,
          description: '',
          selected: path,
          versions: [path],
          status: 'done' as const,
        }));
    }
    return [];
  })();

  const canEdit = state.status === 'waiting' || state.status === 'completed';

  // 当场景数据变化时，初始化编辑描述
  useEffect(() => {
    if (scenes.length > 0) {
      setEditDescs(prev => {
        const next: Record<string, string> = {};
        scenes.forEach(s => { next[s.id] = prev[s.id] ?? s.description; });
        return next;
      });
    }
  }, [scenes]);

  // 当对应片段新增版本或失败时，仅清除该片段的重新生成状态，支持多个任务并行。
  useEffect(() => {
    if (regeneratingIds.size === 0) return;
    setRegeneratingIds(prev => {
      let changed = false;
      const next = new Set(prev);
      for (const id of prev) {
        const scene = scenes.find(item => item.id === id);
        if (!scene) continue;
        const startCount = regenerationStartCounts.current[id] ?? 0;
        if ((scene.versions?.length || 0) > startCount || scene.status === 'failed' || (scene.status === 'done' && scene.selected && scene.selected !== regenerationStartSelections.current[id])) {
          next.delete(id);
          delete regenerationStartCounts.current[id];
          delete regenerationStartSelections.current[id];
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [scenes, regeneratingIds.size]);

  const hasScenes = scenes.length > 0;

  // 保存单个提示词到后端 JSON
  const handleSavePrompt = async (sceneId: string) => {
    const newPrompt = editDescs[sceneId];
    if (!newPrompt) return;

    setSavingIds(prev => new Set(prev).add(sceneId));
    try {
      // 调用后端 API 保存提示词
      const response = await fetch(`/api/project/${sessionId}/artifact/reference_generation`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          segments: scenes.map(s => ({
            segment_id: s.id,
            visual_prompt: s.id === sceneId ? newPrompt : s.description
          }))
        })
      });
      if (response.ok) {
        // 保存成功后关闭编辑模式
        setEditingIds(prev => {
          const next = new Set(prev);
          next.delete(sceneId);
          return next;
        });
        // 更新本地状态，使用保存后的值
        setEditDescs(prev => ({ ...prev, [sceneId]: newPrompt }));
        // 同步更新 artifact 以便后续阶段能获取最新的提示词
        if (onUpdateArtifact && state.artifact?.scenes) {
          const updatedScenes = state.artifact.scenes.map((s: SceneItem) =>
            s.id === sceneId ? { ...s, description: newPrompt } : s
          );
          onUpdateArtifact({ scenes: updatedScenes });
        }
        if (stage?.options?.commerce_video) onSessionUpdate?.(await getProjectStatus(sessionId));
      }
    } catch (error) {
      console.error('保存提示词失败:', error);
    } finally {
      setSavingIds(prev => {
        const next = new Set(prev);
        next.delete(sceneId);
        return next;
      });
    }
  };

  // 切换编辑模式
  const handleToggleEdit = (sceneId: string) => {
    setEditingIds(prev => {
      const next = new Set(prev);
      if (next.has(sceneId)) {
        next.delete(sceneId);
      } else {
        next.add(sceneId);
      }
      return next;
    });
  };

  const handleCancelEdit = (sceneId: string) => {
    const scene = scenes.find(item => item.id === sceneId);
    setEditDescs(prev => ({ ...prev, [sceneId]: scene?.description || '' }));
    setEditingIds(prev => {
      const next = new Set(prev);
      next.delete(sceneId);
      return next;
    });
  };

  const handleUploadImage = async (sceneId: string, file: File) => {
    setUploadingIds(prev => new Set(prev).add(sceneId));
    try {
      const result = await uploadArtifactImage(sessionId, 'reference_generation', 'scenes', sceneId, file);
      if (result.artifact?.scenes) {
        onUpdateArtifact?.({ scenes: result.artifact.scenes });
      }
      setSelectedVersions(prev => ({ ...prev, [sceneId]: result.path }));
      if (stage?.options?.commerce_video) onSessionUpdate?.(await getProjectStatus(sessionId));
    } catch (error) {
      console.error('上传图片失败:', error);
    } finally {
      setUploadingIds(prev => {
        const next = new Set(prev);
        next.delete(sceneId);
        return next;
      });
    }
  };

  const handleRegenerate = (sceneId: string) => {
    const scene = scenes.find(item => item.id === sceneId);
    regenerationStartCounts.current[sceneId] = scene?.versions?.length || 0;
    regenerationStartSelections.current[sceneId] = scene?.selected || '';
    setRegeneratingIds(prev => {
      const next = new Set(prev);
      next.add(sceneId);
      return next;
    });
    onIntervene({ regenerate_scenes: [sceneId] });
  };

  const handleSelectVersion = async (sceneId: string, path: string) => {
    setSelectedVersions(prev => ({ ...prev, [sceneId]: path }));
    // 同步更新 artifact 以便确认时能传递正确的选中图片给阶段5
    if (onUpdateArtifact && state.artifact?.scenes) {
      const updatedScenes = state.artifact.scenes.map((s: SceneItem) =>
        s.id === sceneId ? { ...s, selected: path } : s
      );
      onUpdateArtifact({ scenes: updatedScenes });
    }
    // 自动保存选择
    const selections: Record<string, string> = {};
    scenes.forEach(s => { selections[s.id] = selectedVersions[s.id] || s.selected; });
    selections[sceneId] = path;
    if (onSaveSelections) {
      await onSaveSelections(selections);
    }
  };

  const exportBundle = async () => {
    setExporting(true);
    setExportError('');
    try {
      const query = exportRatio ? `?ratio=${encodeURIComponent(exportRatio)}&resolution=${exportResolution}` : '';
      const response = await fetch(`/api/project/${sessionId}/images/export${query}`);
      if (!response.ok) throw new Error((await response.json()).detail || '整组导出失败');
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = `商品图片-${exportRatio.replace(':', 'x') || '原尺寸'}.zip`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setExportError(error instanceof Error ? error.message : '导出失败');
    } finally { setExporting(false); }
  };

  const redesignBundle = async () => {
    setRedesigning(true); setExportError('');
    try {
      const response = await fetch(`/api/project/${sessionId}/images/redesign`, { method: 'POST' });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || '更新版式失败');
      onUpdateArtifact?.(result.artifact);
      setSelectedVersions(Object.fromEntries(result.artifact.scenes.map((item: SceneItem) => [item.id, item.selected])));
    } catch (reason) { setExportError(reason instanceof Error ? reason.message : '更新版式失败'); }
    finally { setRedesigning(false); }
  };

  return (
    <div className="flex flex-col h-full">
      <div className="flex-1 min-w-0 overflow-y-auto p-4 sm:p-6">
        {state.artifact?.image_workflow && <div className="mb-5 flex flex-wrap items-center gap-3 rounded-xl border border-neutral-200 bg-white p-3">
          <span className="text-xs text-neutral-500">整组导出 · 复用原图排版，无需再次生图</span>
          <button disabled={redesigning || isRunning || !scenes.length || scenes.some(scene => !getSelected(scene) || scene.status === 'running')} onClick={() => void redesignBundle()} className="rounded-lg border border-neutral-300 px-3 py-2 text-xs text-neutral-800 disabled:opacity-40">{redesigning ? '正在更新版式…' : '更新整组版式（不重新生图）'}</button>
          <select aria-label="导出图片比例" className="rounded-lg border border-neutral-200 p-2 text-xs" value={exportRatio} onChange={event => setExportRatio(event.target.value)}>
            <option value="">当前尺寸</option>{['1:1', '3:4', '9:16', '16:9'].map(value => <option key={value} value={value}>{value}</option>)}
          </select>
          {exportRatio && <select aria-label="导出分辨率" className="rounded-lg border border-neutral-200 p-2 text-xs" value={exportResolution} onChange={event => setExportResolution(event.target.value)}><option value="720P">720P</option><option value="1080P">1080P</option></select>}
          <button disabled={exporting || isRunning || !scenes.length || scenes.some(scene => !getSelected(scene))} onClick={() => void exportBundle()} className="flex items-center gap-2 rounded-lg bg-neutral-900 px-4 py-2 text-xs text-white disabled:opacity-40"><Download className="h-4 w-4" />{exporting ? '正在打包…' : '下载整组图片'}</button>
          {exportError && <p role="alert" className="text-xs text-red-600">{exportError}</p>}
        </div>}
        {/* 标题栏 */}
        <div className="flex items-center justify-between mb-1">
          <h2 className="text-lg font-semibold text-gray-800">{stage?.name || '参考图生成'}</h2>
        </div>
        <p className="text-sm text-gray-500 mb-6">
          {stage?.options?.commerce_video ? stage.description : stage?.options?.commerce_assets || state.artifact?.quality_control ? '以商品实图为主要外观参考，背景素材仅提供环境与布光；生成后对照实图检查商品一致性。' : (stage?.description || '基于角色与场景素材生成参考图')}
        </p>

        {/* 运行中 */}
        {state.status === 'running' && (
          <StageProgress message={imageWorkflow ? imageWorkflowProgress(state.progressMessage) : state.progressMessage} fallback={imageWorkflow ? "正在生成商品图片..." : "正在生成参考图..."} progress={state.progress} color="emerald" />
        )}

        {state.error && (
          <div className="text-sm text-red-600 bg-red-50 border border-red-200 p-4 rounded-xl mb-4">{state.error}</div>
        )}

        {/* ═══ 场景列表 ═══ */}
        {hasScenes && (
          <div className="space-y-10">
            {(() => {
              // 按剧集分组
              const episodes: Record<number, SceneItem[]> = {};
              scenes.forEach(s => {
                const ep = (s as any).episode || 1;
                if (!episodes[ep]) episodes[ep] = [];
                episodes[ep].push(s);
              });

              return Object.keys(episodes).sort((a, b) => Number(a) - Number(b)).map(epNum => {
                const epScenes = episodes[Number(epNum)];
                const fallbackTitle = (epScenes[0] as any).episode_title || `第 ${epNum} 集`;
                const scriptTitle = episodeTitleMap[Number(epNum)];
                const episodeTitle = stage?.options?.commerce_video ? `视频版本 ${epNum}${scriptTitle ? `：${scriptTitle}` : ''}` : imageWorkflow ? `第 ${epNum} 组${scriptTitle ? `：${scriptTitle}` : ''}` : (scriptTitle ? `第 ${epNum} 集：${scriptTitle}` : fallbackTitle);
                
                return (
                  <div key={epNum} className="space-y-4">
                    <div className="flex items-center justify-between py-2 px-1 border-b border-gray-100">
                      <div className="flex items-center gap-3">
                        <div className="w-1.5 h-6 bg-neutral-900 rounded-full" />
                        <h3 className="text-base font-bold text-gray-800">{episodeTitle}</h3>
                      </div>
                      <span className="text-[11px] text-neutral-700 font-medium bg-neutral-50 px-2.5 py-1 rounded-full border border-neutral-100 italic">
                        {epScenes.length} {imageWorkflow ? '张图片' : stage?.options?.commerce_video ? '个镜头' : '个片段'}
                      </span>
                    </div>

                    <div className="space-y-4">
                      {epScenes.map((scene, imageIndex) => (
                        <div key={scene.id} className="relative">
                          <SceneRow
                            scene={imageWorkflow ? { ...scene, name: `第 ${imageIndex + 1} 张 · ${scene.name?.includes('片段') ? '商品图片' : scene.name}` } : scene}
                            editDesc={editDescs[scene.id] ?? scene.description}
                            onDescChange={(val) => setEditDescs(prev => ({ ...prev, [scene.id]: val }))}
                            onSavePrompt={() => handleSavePrompt(scene.id)}
                            onRegenerate={() => handleRegenerate(scene.id)}
                            onSelectVersion={(path) => handleSelectVersion(scene.id, path)}
                            isStageRunning={state.status === 'running'}
                            isRegenerating={regeneratingIds.has(scene.id)}
                            isEditing={editingIds.has(scene.id)}
                            onToggleEdit={() => handleToggleEdit(scene.id)}
                            onCancelEdit={() => handleCancelEdit(scene.id)}
                            canEdit={canEdit && scene.render_mode !== 'original'}
                            getSelected={getSelected}
                            allowMissingGenerate={state.status !== 'pending'}
                            onUploadImage={file => handleUploadImage(scene.id, file)}
                            isUploading={uploadingIds.has(scene.id)}
                          />
                          {stage?.options?.commerce_video && scene.last_frame && <figure className="mt-3 rounded-xl border border-neutral-200 p-4"><figcaption className="mb-2 text-xs text-neutral-500">同一镜头的结束画面（首尾帧模式）；修改镜头动作后请重新制作。</figcaption><img src={assetUrl(scene.last_frame)} alt="已验收的镜头尾帧" className="h-40 w-full object-contain" /></figure>}
                          {state.artifact?.image_workflow && scene.selected && scene.status !== 'running' && !regeneratingIds.has(scene.id) && state.status !== 'running' && <CaptionEditor scene={scene} sessionId={sessionId} onSaved={updated => {
                            setSelectedVersions(previous => ({ ...previous, ...Object.fromEntries(updated.map(item => [item.id, item.selected])) }));
                            onUpdateArtifact?.({ scenes: updated });
                          }} />}
                        </div>
                      ))}
                    </div>
                  </div>
                );
              });
            })()}
          </div>
        )}

        {/* 如果有 artifact 数据（即使 status 是 pending），也显示内容 */}
        {!hasScenes && state.status === 'pending' && (
          <div className="text-center text-gray-400 text-sm py-20">等待上一阶段完成...</div>
        )}
      </div>

      {/* 底部操作栏 */}
      <StageActions
        status={state.status}
        onConfirm={onConfirm}
        showConfirm={showConfirm}
        onRegenerate={onRegenerate}
        stageId="reference_generation"
        hasPendingItems={hasPendingItems}
        hasNextStageStarted={hasNextStageStarted}
        isRunning={isRunning}
        confirmDisabled={Boolean(state.artifact?.quality_control) && scenes.some(scene => !getSelected(scene))}
      />
    </div>
  );
}
