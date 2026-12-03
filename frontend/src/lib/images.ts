export type ImageRef = {
  src: string;
  alt: string;
};

const IMAGE_EXT = "png|jpe?g|gif|webp|bmp";
const MARKDOWN_IMAGE = /!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/gi;
const MEDIA_TAG = new RegExp(
  `\\bMEDIA:\\s*([^\\s<>"']+\\.(?:${IMAGE_EXT}))(?=[\\s<>"']|$)`,
  "gi",
);
const ATTACHED_AT = /\[Image attached at:\s*([^\]]+)\]/gi;
const ATTACHED_URL = /\[Image attached:\s*([^\]]+)\]/gi;
const DATA_URL = /data:image\/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+/g;
const LOCAL_IMAGE = new RegExp(
  `(?<![\\w:/])((?:~/|/)[^\\s"'<>()]+\\.(?:${IMAGE_EXT}))(?=[\\s"'<>().,;:]|$)`,
  "gi",
);

function imageSource(raw: string): string {
  const value = raw.trim();
  if (/^(?:data:|https?:|\/api\/)/i.test(value)) return value;
  if (/^(?:~\/|\/)/.test(value)) {
    return `/api/media?path=${encodeURIComponent(value)}`;
  }
  return value;
}

export function extractImages(text: string): ImageRef[] {
  const images: ImageRef[] = [];
  const seen = new Set<string>();

  const add = (raw: string, alt = "Imagem") => {
    const value = raw.trim().replace(/[.,;:]+$/, "");
    if (!value) return;
    const src = imageSource(value);
    if (!src || seen.has(src)) return;
    seen.add(src);
    images.push({ src, alt: alt.trim() || "Imagem" });
  };

  for (const match of text.matchAll(MARKDOWN_IMAGE)) add(match[2], match[1]);
  for (const match of text.matchAll(MEDIA_TAG)) add(match[1]);
  for (const match of text.matchAll(ATTACHED_AT)) add(match[1], "Imagem anexada");
  for (const match of text.matchAll(ATTACHED_URL)) add(match[1], "Imagem anexada");
  for (const match of text.matchAll(DATA_URL)) add(match[0]);
  for (const match of text.matchAll(LOCAL_IMAGE)) add(match[1]);

  return images;
}

export function stripImageReferences(text: string): string {
  return text
    .replace(MARKDOWN_IMAGE, "")
    .replace(MEDIA_TAG, "")
    .replace(ATTACHED_AT, "")
    .replace(ATTACHED_URL, "")
    .replace(DATA_URL, "")
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}
