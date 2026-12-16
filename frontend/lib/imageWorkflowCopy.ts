/** 图片场景的展示术语；保留底层兼容字段，视频场景继续展示原文。 */
export function imageWorkflowProgress(message: string | undefined): string {
  return (message || '')
    .replace(/已完成时长标注，正在划分片段/g, '已整理画面信息，正在规划图片')
    .replace(/正在检查人物站位连续性/g, '正在检查商品位置与画面一致性')
    .replace(/正在设计分镜/g, '正在细化构图')
    .replace(/seg_(\d+)_(\d+)/g, (_, group, image) => `第 ${Number(group)} 组 · 第 ${Number(image)} 张图片`)
    .replace(/第\s*(\d+)\s*集/g, '第 $1 组')
    .replace(/(\d+)\s*集/g, '$1 组')
    .replace(/(\d+)\s*个片段/g, '$1 张图片')
    .replace(/分镜设计/g, '画面规划')
    .replace(/分镜/g, '画面方案')
    .replace(/参考图/g, '成图');
}

export function productViewLabel(value: string): string {
  return ({ '远景': '环境与商品', '中景': '商品主体', '近景': '商品近景', '特写': '细节特写', '过肩近景': '近距离展示' } as Record<string, string>)[value] || value;
}
