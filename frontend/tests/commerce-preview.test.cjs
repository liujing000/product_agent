const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

// 使用项目已有 TypeScript 编译器运行真实模块，无需引入额外测试依赖。
const cache = new Map();
function loadTs(filename) {
  if (cache.has(filename)) return cache.get(filename).exports;
  const record = { exports: {} };
  cache.set(filename, record);
  const javascript = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
  }).outputText;
  const localRequire = name => {
    if (!name.startsWith('.') && !name.startsWith('@/')) return require(name);
    const resolved = name.startsWith('@/') ? path.resolve(__dirname, '..', name.slice(2)) : path.resolve(path.dirname(filename), name);
    return loadTs(fs.existsSync(resolved + '.tsx') ? resolved + '.tsx' : resolved + '.ts');
  };
  vm.runInNewContext(javascript, { module: record, exports: record.exports, require: localRequire, setTimeout, clearTimeout, process }, { filename });
  return record.exports;
}

const { assetUrl } = loadTs(path.resolve(__dirname, '../components/stages/utils.ts'));

test('最近创作按会话自己的阶段判断完成，图片不需要等待视频阶段', () => {
  const { stageProgressLabel, isSessionDone } = loadTs(path.resolve(__dirname, '../components/HomePage.tsx'));
  const item = { id: 'image', stages: { script_generation: 'completed', storyboard: 'completed', reference_generation: 'completed' },
    stageIds: ['script_generation', 'storyboard', 'reference_generation'] };
  assert.equal(isSessionDone(item), true);
  assert.equal(stageProgressLabel(item).text, '已完成');
  assert.equal(stageProgressLabel({ ...item, stageIds: [...item.stageIds, 'video_generation'] }).text.startsWith('已完成：'), true);
});

test('最近创作区分未开始、生成中、等待确认和失败', () => {
  const { stageProgressLabel } = loadTs(path.resolve(__dirname, '../components/HomePage.tsx'));
  for (const [status, text] of [['pending', '未开始'], ['running', '生成中'], ['waiting', '等待确认'], ['error', '生成失败，请重试'], ['stopped', '已停止']]) {
    assert.equal(stageProgressLabel({ stages: { script_generation: status } }).text, text);
  }
});

test('服务器绝对路径转换为公开图片地址，不把电脑目录作为网页路由', () => {
  assert.equal(assetUrl('/Users/demo/Projects/product-agent/backend/code/result/image/demo/source/reference.png'), '/code/result/image/demo/source/reference.png');
  assert.equal(assetUrl('/app/code/result/image/demo/source/商品 图.png'), '/code/result/image/demo/source/%E5%95%86%E5%93%81%20%E5%9B%BE.png');
  assert.equal(assetUrl('C:\\app\\backend\\code\\result\\image\\demo\\source\\reference.png'), '/code/result/image/demo/source/reference.png');
});

test('现有公开地址、相对产物路径和外部图片地址保持可用', () => {
  for (const value of ['/code/result/image/demo.png', 'https://example.com/image.png', 'blob:example', 'data:image/png;base64,abc']) assert.equal(assetUrl(value), value);
  assert.equal(assetUrl('code/result/image/demo.png'), '/code/result/image/demo.png');
  assert.equal(assetUrl(''), '');
});

test('商品实图尚未加载成功时，资料确认按钮不可点击', () => {
  const Component = loadTs(path.resolve(__dirname, '../components/stages/CommercePlanStage.tsx')).default;
  const html = renderToStaticMarkup(React.createElement(Component, {
    stage: { id: 'script_generation', name: '商品资料确认', options: { commerce_view: 'brief' } },
    state: { status: 'waiting', progress: 100, artifact: { reference_image: '/app/code/result/image/demo/source/reference.png' } },
    sessionId: 'demo', onConfirm() {}, onIntervene() {}, onRegenerate() {}, showConfirm: true, isRunning: false,
  }));
  assert.match(html, /src="\/code\/result\/image\/demo\/source\/reference.png/);
  assert.match(html, /<button[^>]*disabled=""/);
});

test('资料确认页允许修改资料，即使图片尚未加载成功也能更换实图', () => {
  const Component = loadTs(path.resolve(__dirname, '../components/stages/CommercePlanStage.tsx')).default;
  const html = renderToStaticMarkup(React.createElement(Component, {
    stage: { id: 'script_generation', name: '商品资料确认', options: { commerce_view: 'brief' } },
    state: { status: 'waiting', progress: 100, artifact: { reference_image: '/app/code/result/image/demo/source/reference.png' } },
    sessionId: 'demo', onConfirm() {}, onIntervene() {}, onRegenerate() {}, showConfirm: true, isRunning: false,
  }));
  assert.match(html, /修改资料/);
});

test('视频方案显示镜头和旁白，配音校验失败时不能确认继续', () => {
  const Component = loadTs(path.resolve(__dirname, '../components/stages/CommerceVideoPlanStage.tsx')).default;
  const html = renderToStaticMarkup(React.createElement(Component, {
    stage: { id: 'character_design', name: '视频方案', options: { commerce_video_view: 'plan' } },
    state: { status: 'waiting', artifact: { ready_for_confirmation: false, validation_errors: ['旁白超时，请缩短'],
      episodes: [{ episode_title: '商品展示', segments: [{ purpose: '真实卖点', narration: '哑光釉面', total_duration: 5, audio_duration: 1, audio_path: 'voice.mp3', frame_mode: 'source' }] }] } },
    onConfirm() {}, onIntervene() {}, showConfirm: true, isRunning: false,
  }));
  assert.match(html, /视频版本/);
  assert.match(html, /旁白实测/);
  assert.match(html, /旁白超时/);
  assert.match(html, /<button[^>]*disabled=""/);
  assert.doesNotMatch(html, /第.*集/);
});

test('视频商品资料页使用视频说明，不再提示图片策划', () => {
  const Component = loadTs(path.resolve(__dirname, '../components/stages/CommercePlanStage.tsx')).default;
  const html = renderToStaticMarkup(React.createElement(Component, {
    stage: { id: 'script_generation', name: '商品资料确认', options: { commerce_view: 'brief', commerce_video: true } },
    state: { status: 'waiting', artifact: { brief_values: { platform: '抖音', duration: '15秒' } } },
    onConfirm() {}, onIntervene() {}, showConfirm: true, isRunning: false,
  }));
  assert.match(html, /视频方案策划/);
  assert.match(html, /投放平台/);
  assert.doesNotMatch(html, /开始图片策划/);
});

test('首页分组保留所有字段，自定义字段仍可填写', () => {
  const { groupBriefFields } = loadTs(path.resolve(__dirname, '../lib/briefLayout.ts'));
  const fields = ['product_name', 'platform', 'duration', 'audio_mode', 'voice', 'custom_attribute'].map(id => ({ id, label: id }));
  const groups = groupBriefFields(fields);
  assert.deepEqual(Array.from(groups.product, f => f.id), ['product_name', 'custom_attribute']);
  assert.deepEqual(Array.from(groups.presentation, f => f.id), ['platform', 'duration']);
  assert.deepEqual(Array.from(groups.sound, f => f.id), ['audio_mode', 'voice']);
  assert.equal(new Set([...groups.product, ...groups.presentation, ...groups.sound].map(f => f.id)).size, fields.length);
});

test('制作选项显示选中值，无旁白时隐藏声音选择但保留其他选项', () => {
  const { ScenarioFields } = loadTs(path.resolve(__dirname, '../components/ScenarioBrief.tsx'));
  const html = renderToStaticMarkup(React.createElement(ScenarioFields, {
    compact: true, values: { audio_mode: '无旁白', duration: '30秒' }, onChange() {},
    fields: [
      { id: 'duration', label: '目标时长', type: 'select', options: [{ value: '15秒', label: '15秒' }, { value: '30秒', label: '30秒' }] },
      { id: 'voice', label: '旁白声音', type: 'select', options: [{ value: '自然男声', label: '自然男声' }] },
      { id: 'music', label: '背景音乐', type: 'select', options: [{ value: '无背景音乐', label: '无背景音乐' }] },
    ],
  }));
  assert.match(html, /aria-pressed="true"[^>]*>30秒/);
  assert.match(html, /背景音乐/);
  assert.doesNotMatch(html, /旁白声音/);
});

test('重新检查后展示最新旁白校验，不再被旧的请求错误覆盖', () => {
  const Component = loadTs(path.resolve(__dirname, '../components/stages/CommerceVideoPlanStage.tsx')).default;
  const props = {
    stage: { id: 'character_design', name: '视频方案' },
    state: { status: 'waiting', error: 'int() old error', artifact: { ready_for_confirmation: false, validation_errors: ['镜头3旁白实际5.4秒，超过5秒镜头'] } },
    onConfirm() {}, onIntervene() {}, isRunning: false, showConfirm: true,
  };
  const html = renderToStaticMarkup(React.createElement(Component, props));
  assert.match(html, /镜头3旁白实际5.4秒/);
  assert.doesNotMatch(html, /int\(\) old error/);
  const failed = renderToStaticMarkup(React.createElement(Component, { ...props, state: { ...props.state, status: 'error', error: '本次网络连接失败' } }));
  assert.match(failed, /本次网络连接失败/);
});
