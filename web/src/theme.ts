function luminance([r, g, b]: number[]) {
  const component = (channel: number) => {
    const s = channel / 255
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * component(r) + 0.7152 * component(g) + 0.0722 * component(b)
}
export function readableAccent(hex: string) {
  let channels = [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16))
  while (1.05 / (luminance(channels) + 0.05) < 4.5) channels = channels.map((n) => Math.floor(n * 0.96))
  return "#" + channels.map((n) => n.toString(16).padStart(2, "0")).join("")
}
