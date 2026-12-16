'use client';

import { useRef, useState } from 'react';
import { ArrowUpRight, Check, ImagePlus, Loader2, X } from 'lucide-react';
import type { ScenarioUi } from '@/lib/workflowApi';
import { uploadMedia } from '@/lib/workflowApi';

export interface ReferenceImage {
  name: string;
  path: string;
  previewUrl?: string;
}

interface Props {
  ui: ScenarioUi;
  values: Record<string, string>;
  onChange: (values: Record<string, string>) => void;
  image: ReferenceImage | null;
  onImageChange: (image: ReferenceImage | null) => void;
  onUploading: (busy: boolean) => void;
}

export function ScenarioFields({ fields, values, onChange, compact = false }: {
  fields: NonNullable<ScenarioUi['brief_fields']>;
  values: Record<string, string>;
  onChange: (values: Record<string, string>) => void;
  compact?: boolean;
}) {
  return <div className={compact ? 'sfa-option-fields' : 'sfa-brief-fields'}>{fields.filter(field => !(compact && field.id === 'voice' && values.audio_mode === '无旁白')).map(field => {
    const value = values[field.id] || field.options?.[0]?.value || '';
    const segmented = compact && ['duration', 'audio_mode', 'voice', 'subtitles'].includes(field.id) && field.options;
    return <div className={`sfa-field ${['selling_points', 'detail_features', 'specifications_table'].includes(field.id) ? 'sfa-field-wide' : ''}`} key={field.id}>
      <label className="sfa-field-label" htmlFor={segmented ? undefined : `brief-${field.id}`}>{field.label}{field.required && <span className="sfa-field-required">必填</span>}</label>
      {segmented ? <div className="sfa-segmented-options" role="group" aria-label={field.label}>{field.options!.map(option => <button type="button" key={option.value} aria-pressed={value === option.value} onClick={() => onChange({ ...values, [field.id]: option.value })}>{option.label.replace('成片', '')}</button>)}</div>
        : field.type === 'select' ? <select id={`brief-${field.id}`} className="sfa-brief-input" value={value} onChange={event => onChange({ ...values, [field.id]: event.target.value })}>{field.options?.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</select>
        : ['selling_points', 'detail_features', 'specifications_table'].includes(field.id) ? <textarea id={`brief-${field.id}`} rows={2} value={values[field.id] || ''} placeholder={field.placeholder} className="sfa-brief-input sfa-fact-textarea" onChange={event => onChange({ ...values, [field.id]: event.target.value })} />
        : <input id={`brief-${field.id}`} value={values[field.id] || ''} onChange={event => onChange({ ...values, [field.id]: event.target.value })} placeholder={field.placeholder} className="sfa-brief-input" />}
    </div>;
  })}</div>;
}

/** 资料字段及文案均来自场景声明，供不同行业场景复用。 */
export default function ScenarioBrief({ ui, values, onChange, image, onImageChange, onUploading }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const handleUpload = async (file?: File) => {
    if (!file || busy) return;
    setError('');
    if (!/\.(png|jpe?g|webp|bmp)$/i.test(file.name) || file.size > 25 * 1024 * 1024) {
      setError('请选择不超过 25 MB 的 JPG、PNG、WebP 或 BMP 图片');
      if (inputRef.current) inputRef.current.value = '';
      return;
    }
    setBusy(true);
    onUploading(true);
    try {
      const uploaded = await uploadMedia(file);
      onImageChange({ name: file.name, path: uploaded.file_path, previewUrl: URL.createObjectURL(file) });
    } catch (err) {
      setError(err instanceof Error ? err.message : '图片上传失败，请重试');
    } finally {
      setBusy(false);
      onUploading(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  };

  return (
    <section className="sfa-brief" aria-busy={busy} aria-labelledby="product-brief-title">
      <div className="sfa-panel-title-row"><h2 id="product-brief-title" className="sfa-panel-heading"><span className="sfa-section-index">01</span>{ui.brief_title || '资料'}</h2><span className="sfa-panel-tag">实图为准</span></div>
      <p className="sfa-panel-description">上传商品，补充真实卖点。</p>
      <div className="sfa-brief-body">
      {ui.reference_image_label && (
        <div className="sfa-product-upload">
          <input ref={inputRef} type="file" accept=".jpg,.jpeg,.png,.webp,.bmp" className="hidden" aria-label={ui.reference_image_label}
            onChange={event => void handleUpload(event.target.files?.[0])} />
          <button type="button" disabled={busy} className="sfa-product-dropzone" onClick={() => inputRef.current?.click()}
            onDragOver={event => event.preventDefault()}
            onDrop={event => { event.preventDefault(); void handleUpload(event.dataTransfer.files?.[0]); }}>
            {image?.previewUrl ? (
              <img className="sfa-product-preview" src={image.previewUrl} alt={`已上传商品：${image.name}`} />
            ) : (
              <span className="sfa-upload-placeholder"><ImagePlus strokeWidth={1.2} /><strong>{ui.reference_image_label}</strong><span>点击选择或拖入图片</span></span>
            )}
            {busy && <span className="sfa-upload-progress"><Loader2 className="h-5 w-5 animate-spin" />上传中</span>}
            {image && !busy && <span className="sfa-preview-badge"><Check className="h-3 w-3" />已上传实图</span>}
          </button>
          <div className="sfa-product-upload-caption">
            <span title={image?.name}>{image ? image.name : 'JPG / PNG / WebP · ≤ 25 MB'}</span>
            {image && <button type="button" disabled={busy} onClick={() => onImageChange(null)} aria-label="移除商品实图"><X className="h-3.5 w-3.5" /></button>}
          </div>
          {image && <button type="button" disabled={busy} onClick={() => inputRef.current?.click()} className="sfa-replace-image">更换图片<ArrowUpRight className="h-3 w-3" /></button>}
        </div>
      )}
      <ScenarioFields fields={ui.brief_fields || []} values={values} onChange={onChange} />
      </div>
      {ui.reference_image_hint && <p className="sfa-brief-hint">{ui.reference_image_hint}</p>}
      {error && <p role="alert" className="mt-2 text-xs text-red-500">{error}</p>}
    </section>
  );
}
