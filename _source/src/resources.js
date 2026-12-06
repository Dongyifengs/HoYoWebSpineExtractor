const bundles = new Map();

export function remoteUrl(value) {
  const url = new URL(value);
  if (url.protocol !== 'https:' || url.username || url.password) throw new Error('资源必须使用公开的 HTTPS 地址');
  return url.href;
}

export async function fetchResource(url, kind = 'text', timeout = 25000, integrity = '') {
  let response;
  try {
    response = await fetch(remoteUrl(url), { signal: AbortSignal.timeout(timeout), credentials: 'omit', integrity });
  } catch (error) {
    if (integrity) throw new Error('未能读取与快照一致的官方文件，请检查网络或查看更新的快照', { cause: error });
    throw error;
  }
  if (!response.ok) throw new Error(`官方资源读取失败（HTTP ${response.status}）`);
  return kind === 'binary' ? response.arrayBuffer() : kind === 'blob' ? response.blob() : response.text();
}

export async function readSource(source, items) {
  if (!source.format?.startsWith('embedded-')) {
    const data = await fetchResource(source.url, source.format === 'skel' ? 'binary' : 'text', 25000, source.integrity);
    return source.format === 'json' ? JSON.parse(data) : data;
  }
  const cacheKey = source.integrity ? `${source.url}|${source.integrity}` : source.url;
  const cached = bundles.has(cacheKey);
  if (!bundles.has(cacheKey)) {
    const keys = [...new Set([source.key, ...items.flatMap((item) => [item.skeleton, item.atlas, ...(item.textures || [])])
      .filter((ref) => ref?.url === source.url && ref.key).map((ref) => ref.key)])];
    // Official bundles can exceed 16 MB. Allow a cold CDN fetch to finish;
    // every skeleton in this bundle still shares the same request and decoder.
    const promise = Promise.all([fetchResource(source.url, 'text', 90000, source.integrity), import('./source-decoder.js')])
      .then(async ([text, { decodeBundle }]) => {
        const hashes = new Set(items.flatMap((item) => [item.skeleton, item.atlas, ...(item.textures || [])])
          .filter((ref) => ref?.url === source.url && ref.sourceSha256).map((ref) => ref.sourceSha256));
        if (hashes.size) {
          const hash = [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)))].map((b) => b.toString(16).padStart(2, '0')).join('');
          if (hashes.size !== 1 || !hashes.has(hash)) throw new Error('官方脚本已更新，等待重新同步索引');
        }
        return decodeBundle(text, keys);
      });
    bundles.set(cacheKey, promise);
    promise.catch(() => bundles.delete(cacheKey));
  }
  const pending = bundles.get(cacheKey);
  const values = await pending;
  if (!values.has(source.key) && cached) {
    if (bundles.get(cacheKey) === pending) bundles.delete(cacheKey);
    return readSource(source, items);
  }
  if (!values.has(source.key)) throw new Error('资源定位键与索引不匹配');
  return values.get(source.key);
}

// Embedded sources are decoded as data; remote activity scripts are never executed.
export async function copySourceText(source, items) {
  if (!source.key) return remoteUrl(source.url);
  const value = await readSource(source, items);
  if (source.format === 'embedded-json') {
    return JSON.stringify(typeof value === 'string' ? JSON.parse(value) : value, null, 2);
  }
  if (typeof value !== 'string') throw new Error('此资源无法复制为文本，请下载文件');
  return value;
}

export async function downloadSourceBlob(source, items) {
  if (!source.key) return fetchResource(source.url, 'blob', 25000, source.integrity);
  const value = await readSource(source, items);
  if (source.format === 'embedded-image') {
    if (typeof value !== 'string' || !/^data:image\/[\w+.-]+;base64,/i.test(value)) {
      throw new Error('内嵌图片格式无效');
    }
    const response = await fetch(value);
    return response.blob();
  }
  if (source.format === 'embedded-json') {
    const data = typeof value === 'string' ? JSON.parse(value) : value;
    return new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  }
  if (typeof value === 'string') return new Blob([value], { type: 'text/plain;charset=utf-8' });
  if (value instanceof ArrayBuffer || ArrayBuffer.isView(value)) return new Blob([value]);
  throw new Error('此资源无法保存为文件');
}

// No activity file is written to disk. Atlas names map explicitly to official URLs.
export async function prepareAssets(item, items) {
  const [skeleton, atlas, textures] = await Promise.all([
    readSource(item.skeleton, items),
    readSource(item.atlas, items),
    Promise.all(item.textures.map(async (texture) => [texture.page, texture.format === 'embedded-image'
      ? await readSource(texture, items) : texture.integrity ? await fetchResource(texture.url, 'blob', 25000, texture.integrity) : remoteUrl(texture.url)])),
  ]);
  return { atlas, textures: new Map(textures), source: skeleton };
}

export function loadImage(url, signal) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    const objectUrl = url instanceof Blob ? URL.createObjectURL(url) : null;
    image.crossOrigin = 'anonymous';
    const finish = (error) => {
      clearTimeout(timer);
      signal.removeEventListener('abort', cancel);
      image.onload = image.onerror = null;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      if (error) { image.removeAttribute('src'); reject(error); } else resolve(image);
    };
    const cancel = () => finish(new DOMException('预览已关闭', 'AbortError'));
    const timer = setTimeout(() => finish(new Error('官方贴图加载超时，请重试')), 25000);
    image.onload = () => finish();
    image.onerror = () => finish(new Error('官方贴图加载失败，请检查在线链接与跨域访问'));
    signal.addEventListener('abort', cancel, { once: true });
    if (signal.aborted) cancel(); else image.src = objectUrl || url;
  });
}
