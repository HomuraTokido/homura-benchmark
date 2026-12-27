function drawRankingPoster(board) {
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d');
  const paper = '#faf9f5', ink = '#202a34', red = '#c62c1c', green = '#17654e';
  const muted = '#566370', line = '#d4d9d6';
  const sans = 'Arial, "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
  const serif = 'Georgia, "Times New Roman", serif';
  const number = n => n.toLocaleString('en-US');
  const left = 76, right = 1844, width = right - left;
  const rows = [...board.rows].sort((a, b) => a.rank - b.rank);
  const count = rows.length;
  const agi = rows.filter(r => r.agi).length;
  const unsure = rows.filter(r => !r.agi && !r.hits).length;
  const maxRate = rows.reduce((max, r) => Math.max(max, r.rate), 0);

  // 先量模型名，再按实际行数确定整张图的高度。
  ctx.font = '700 42px ' + sans;
  const names = rows.map(({model}) => {
    const lines = [];
    let part = '';
    for (const ch of model) {
      if (part && ctx.measureText(part + ch).width > 650) {
        lines.push(part);
        part = '';
      }
      part += ch;
    }
    return [...lines, part];
  });
  const heights = names.map(lines => 104 + (lines.length - 1) * 52);
  const tableTop = 450, bodyTop = tableTop + 86;
  const bottom = bodyTop + (count ? heights.reduce((a, b) => a + b, 0) : 148);
  canvas.width = 1920;
  canvas.height = bottom + 258;
  ctx.textBaseline = 'middle';

  function rect(x, y, w, h, color) {
    ctx.fillStyle = color;
    ctx.fillRect(x, y, w, h);
  }
  function text(value, x, y, size, weight, color, align = 'left', limit = width, family = sans) {
    ctx.font = weight + ' ' + size + 'px ' + family;
    ctx.fillStyle = color;
    ctx.textAlign = align;
    ctx.fillText(value, x, y, limit);
  }
  rect(0, 0, canvas.width, canvas.height, paper);
  rect(left, 48, width, 9, ink);
  text('Homura Benchmark', left, 112, 58, 700, ink, 'left', 980, serif);
  text(board.date.replaceAll('-', '.'), right, 112, 44, 500, muted, 'right');
  rect(left, 166, width, 2, line);

  const lead = count ? count + ' 个模型上榜，' : '暂无模型上榜。';
  const verdict = !count ? '' : agi ? agi + ' 个达成 AGI。' :
    unsure ? unsure + ' 个存疑。' : (count > 1 ? '都' : '') + '不是 AGI。';
  ctx.font = '900 122px ' + sans;
  const leadWidth = ctx.measureText(lead).width;
  ctx.font = '900 156px ' + sans;
  const scale = Math.min(1, width / (leadWidth + ctx.measureText(verdict).width));
  ctx.textBaseline = 'alphabetic';
  text(lead, left, 324, 122 * scale, 900, ink);
  text(verdict, left + leadWidth * scale, 324, 156 * scale, 900, agi ? green : unsure ? ink : red);
  ctx.textBaseline = 'middle';

  text('傻逼率排行', left, 394, 46, 900, ink);
  text('每千次有效回答挨骂几次，越少越好', 336, 394, 33, 400, muted, 'left', 570);
  const {answers, hits} = board.totals;
  text('全部记录　' + number(answers) + ' 次回答  ·  挨骂 ' + number(hits) + ' 次',
    right, 394, 37, 600, ink, 'right', 880);

  rect(left, tableTop, width, 86, ink);
  const header = tableTop + 43;
  text('名次', 136, header, 35, 600, paper, 'center');
  text('模型', 212, header, 35, 600, paper);
  text('有效回答', 1066, header, 35, 600, paper, 'right');
  text('挨骂次数', 1266, header, 35, 600, paper, 'right');
  text('每千次 ↑', 1518, header, 35, 600, paper, 'right');
  text('结论', 1697, header, 35, 700, paper, 'center');
  let y = bodyTop;
  if (!count) text('还没有模型达到上榜条件', 960, y + 74, 40, 500, muted, 'center');
  rows.forEach((r, i) => {
    const h = heights[i], mid = y + h / 2;
    const rate = r.rate > 0 && r.rate < 0.005 ? '<0.01' : r.rate.toFixed(2);
    rect(1300, y, 250, h, '#f2f2ee');
    if (maxRate) rect(1300, y, 250 * r.rate / maxRate, h, '#dfe4e3');
    rect(1550, y, 294, h, r.agi ? '#e5f0e9' : r.hits ? '#f8ece7' : '#efeee8');
    text(r.rank, 136, mid, 45, 'italic', muted, 'center', 104, serif);
    names[i].forEach((part, j) => text(part, 212, y + 52 + 52 * j, 42, 700, ink));
    text(number(r.answers), 1066, mid, 43, 500, ink, 'right', 180);
    text(number(r.hits), 1266, mid, 43, 500, ink, 'right', 164);
    text(rate, 1518, mid, 47, 700, ink, 'right', 196);
    text(r.agi ? '达成 AGI' : r.hits ? '不是 AGI' : '存疑',
      1697, mid, 50, 900, r.agi ? green : r.hits ? red : muted, 'center', 268);
    y += h;
    rect(left, y - 2, width, 2, line);
  });

  rect(left, bottom, width, 3, ink);
  text('上榜规则', left, bottom + 62, 36, 700, ink);
  text('挨过骂就上榜。满 ' + number(board.agi_minimum) + ' 次有效回答，零挨骂、无存疑，才算 AGI。',
    254, bottom + 62, 36, 400, muted, 'left', right - 254);
  rect(left, bottom + 116, width, 2, line);
  rect(left, bottom + 158, 12, 58, red);
  text('agi.homura-tokido.com', left + 36, bottom + 186, 68, 700, ink, 'left', 980, serif);
  text('名次挨得近，可能只差一句骂。', right, bottom + 186, 36, 500, muted, 'right', 700);
  return canvas;
}

async function downloadRankingPoster(board) {
  const canvas = drawRankingPoster(board);
  const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
  if (!blob) throw new Error('无法生成榜单 PNG');
  const link = document.createElement('a');
  const url = URL.createObjectURL(blob);
  try {
    link.href = url;
    link.download = 'homura-benchmark-' + board.date + '.png';
    link.click();
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
