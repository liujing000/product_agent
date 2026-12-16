'use client';

import { useEffect, useRef, useState } from 'react';
import ScenarioBrief, { type ReferenceImage } from '../ScenarioBrief';
import type { ProjectStatus, ScenarioUi } from '@/lib/workflowApi';
import { assetUrl } from './utils';

interface EditableBrief {
  ui: ScenarioUi;
  brief_values: Record<string, string>;
  reference_image: string;
  requirements: string;
  has_downstream_content: boolean;
}

export default function ProductBriefEditor({ sessionId, onSaved, onClose }: {
  sessionId: string;
  onSaved: (snapshot: ProjectStatus) => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [loaded, setLoaded] = useState<EditableBrief | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [requirements, setRequirements] = useState('');
  const [image, setImage] = useState<ReferenceImage | null>(null);
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const busy = uploading || saving;
  const changed = Boolean(loaded && (JSON.stringify(values) !== JSON.stringify(loaded.brief_values || {})
    || requirements !== (loaded.requirements || '') || image?.path !== loaded.reference_image));
  useEffect(() => {
    const url = image?.previewUrl;
    return () => { if (url?.startsWith('blob:')) URL.revokeObjectURL(url); };
  }, [image?.previewUrl]);

  useEffect(() => {
    dialog.current?.showModal();
    const controller = new AbortController();
    void (async () => {
      try {
        const response = await fetch(`/api/project/${sessionId}/brief`, { signal: controller.signal });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || '读取商品资料失败');
        setLoaded(result);
        setValues(result.brief_values || {});
        setRequirements(result.requirements || '');
        setImage(result.reference_image ? { name: result.reference_image.split('/').pop(), path: result.reference_image, previewUrl: assetUrl(result.reference_image) } : null);
      } catch (reason) {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '读取资料失败');
      }
    })();
    return () => controller.abort();
  }, [sessionId]);

  const save = async () => {
    if (!loaded || !image || busy || !changed) return;
    setSaving(true); setError('');
    try {
      const response = await fetch(`/api/project/${sessionId}/brief`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ brief_values: values, requirements, reference_image: image.path === loaded.reference_image ? undefined : image.path }) });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '资料保存失败，请检查输入后重试');
      onSaved(result);
    } catch (reason) { setError(reason instanceof Error ? reason.message : '保存失败'); }
    finally { setSaving(false); }
  };

  return <dialog ref={dialog} aria-labelledby="edit-product-brief" className="fixed inset-0 m-auto max-h-[90vh] w-[min(960px,94vw)] overflow-y-auto rounded-2xl border border-neutral-200 bg-white p-6 text-neutral-900 shadow-xl backdrop:bg-black/30"
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
    <div className="mb-5 flex items-center justify-between gap-4"><h2 id="edit-product-brief" className="text-lg font-semibold">修改商品资料</h2><button type="button" disabled={busy} onClick={onClose} className="text-sm text-neutral-500 disabled:opacity-40">取消修改</button></div>
    {loaded ? <>
      <fieldset disabled={saving}><ScenarioBrief ui={loaded.ui} values={values} onChange={setValues} image={image} onImageChange={setImage} onUploading={setUploading} />
      <label className="mt-5 block text-sm font-medium">{loaded.ui.requirements_label || '补充要求'}<textarea value={requirements} maxLength={10000} onChange={event => setRequirements(event.target.value)} className="mt-2 min-h-28 w-full rounded-xl border border-neutral-200 p-3 text-sm font-normal" placeholder="填写希望保留或调整的画面要求，可留空" /></label>
      </fieldset><p className="mt-3 text-xs leading-relaxed text-neutral-500">只填写有依据的商品信息。原附件资料会保留，本次确认的资料优先。更换实图会另存版本，保留旧文件。</p>
      {loaded.has_downstream_content && <p className="mt-3 rounded-lg bg-neutral-100 p-3 text-sm">保存后，旧策划和成图将回到待制作，需要按新资料重新确认。已保存的图片文件不会删除。</p>}
      <div className="mt-5 flex justify-end gap-3"><button type="button" disabled={busy} onClick={onClose} className="rounded-lg border border-neutral-200 px-4 py-2 text-sm disabled:opacity-40">取消</button><button type="button" disabled={busy || !image || !changed} onClick={() => void save()} className="rounded-lg bg-neutral-900 px-4 py-2 text-sm text-white disabled:opacity-40">{saving ? '正在保存…' : uploading ? '正在上传…' : '保存修改，重新核对'}</button></div>
    </> : !error && <p role="status" className="py-10 text-center text-sm text-neutral-500">正在读取商品资料…</p>}
    {error && <p role="alert" className="mt-3 text-sm text-red-600">{error}</p>}
  </dialog>;
}
