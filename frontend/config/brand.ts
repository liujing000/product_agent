/* ─── 品牌配置（可通过 NEXT_PUBLIC_APP_* 环境变量覆盖，构建时内联） ─── */
export interface BrandConfig {
    name: string;
    tagline: string;
    storagePrefix: string;
}

export const brand: BrandConfig = {
    name: process.env.NEXT_PUBLIC_APP_NAME || '上镜 AI',
    tagline: process.env.NEXT_PUBLIC_APP_TAGLINE || '电商商品图与带货视频创作',
    storagePrefix: 'sfa',
};
