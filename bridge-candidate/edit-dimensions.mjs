const ASPECTS = Object.freeze({
  '16:9': Object.freeze({ width: 16, height: 9, baseWidth: 1920, baseHeight: 1080 }),
  '9:16': Object.freeze({ width: 9, height: 16, baseWidth: 1080, baseHeight: 1920 }),
  '1:1': Object.freeze({ width: 1, height: 1, baseWidth: 1080, baseHeight: 1080 }),
});

function even(value) {
  return Math.max(2, Math.round(value / 2) * 2);
}

export function editDimensions({ aspect = '16:9', targetResolution = '1080p', targetWidth } = {}) {
  const ratio = ASPECTS[aspect];
  if (!ratio) throw new Error(`Unsupported aspect ratio: ${aspect}`);
  if (targetResolution !== '720p' && targetResolution !== '1080p') {
    throw new Error(`Unsupported target resolution: ${targetResolution}`);
  }
  if (targetWidth !== undefined && (!Number.isInteger(targetWidth) || targetWidth < 640 || targetWidth > 7680)) {
    throw new Error('target_width must be an integer from 640 through 7680.');
  }

  const width = even(targetWidth ?? (targetResolution === '720p' ? 1280 : ratio.baseWidth));
  const exactHeight = width * ratio.height / ratio.width;
  if (exactHeight > 4320) {
    throw new Error(`Requested ${aspect} output at width ${width} exceeds the 4320-pixel height limit.`);
  }
  return { width, height: even(exactHeight) };
}
