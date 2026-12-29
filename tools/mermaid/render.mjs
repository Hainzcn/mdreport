// One source on stdin, one JSON result on stdout. No webview or external assets.
import { readFileSync } from 'node:fs';
import mermaid from '@mermaid-js/mermaid-base';
import flowchart from '@mermaid-js/diagram-flowchart';
import sequence from '@mermaid-js/diagram-sequence';
import state from '@mermaid-js/diagram-state';
import classes from '@mermaid-js/diagram-class';
import er from '@mermaid-js/diagram-er';
import gantt from '@mermaid-js/diagram-gantt';
import pie from '@mermaid-js/diagram-pie';
import mindmap from '@mermaid-js/diagram-mindmap';
import { svgPathProperties } from 'svg-path-properties';

await mermaid.registerPlugins([flowchart, sequence, state, classes, er, gantt, pie, mindmap]);
mermaid.initialize({
  startOnLoad: false, deterministic: true, securityLevel: 'strict', linkSchemes: [],
  output: { cssVariables: false }, theme: 'default', fontFamily: 'Microsoft YaHei',
  gantt: { useWidth: 680, fontSize: 14, sectionFontSize: 14, barHeight: 24 },
});

const presets = {
  academic: { theme: 'neutral' },
  technical: { theme: 'base', themeVariables: {
    primaryColor: '#e4f0fa', primaryBorderColor: '#356994', primaryTextColor: '#173958',
    secondaryColor: '#d7eee9', tertiaryColor: '#f1f5f9', lineColor: '#345b78',
  } },
  colorful: { theme: 'redux-color' },
  presentation: { theme: 'base', themeVariables: {
    primaryColor: '#ffdf87', primaryBorderColor: '#102f5c', primaryTextColor: '#102f5c',
    secondaryColor: '#94d9ec', tertiaryColor: '#e2eaf6', lineColor: '#a13b0d',
    fontSize: '18px', nodeStrokeWidth: 2,
  } },
};

// redux-color assigns a palette to subgraphs, but leaves ordinary nodes white.
// For the colorful preset, tint only nodes still using both stock colors.
function colorNodes(svg) {
  const colors = [['#dbeafe', '#3563a4'], ['#ffebcd', '#b86518'],
    ['#d4f4e8', '#197666'], ['#ebe2fd', '#7951ae'], ['#fce0e9', '#b45076']];
  let index = 0;
  return svg.replace(/(<g class="node default"[^>]*><\w+[^>]*?)fill="#ffffff" stroke="#28253d"/g,
    (_, prefix) => {
      const [fill, stroke] = colors[index++ % colors.length];
      return prefix + 'fill="' + fill + '" stroke="' + stroke + '"';
    });
}

// MuPDF ignores stroke-dasharray. Materialize dashed connectors as short
// subpaths, keeping the original line color, transforms and arrowheads.
function dashedEdges(svg) {
  let budget = 50000;
  return svg.replace(/<(?:path|line)\b[^>]*\bstroke-dasharray="[\d., ]+"[^>]*\/>/g, tag => {
    const attr = key => tag.match(new RegExp(' ' + key + '="([^"]*)"'))?.[1];
    const pattern = attr('stroke-dasharray').trim().split(/[, ]+/).map(Number);
    if (!pattern.every(n => n >= 0) || !pattern.some(n => n > 0)) return tag;
    const d = attr('d') ?? ('M' + attr('x1') + ',' + attr('y1') + 'L' + attr('x2') + ',' + attr('y2'));
    const path = new svgPathProperties(d);
    const length = path.getTotalLength();
    const point = t => {
      if (--budget < 0) throw new Error('虚线路径过长，请简化图表');
      const { x, y } = path.getPointAtLength(t);
      return x.toFixed(2) + ',' + y.toFixed(2);
    };
    let segments = '';
    for (let t = 0, i = 0; t < length; i++) {
      const end = Math.min(length, t + pattern[i % pattern.length]);
      if (i % 2 === 0) {
        segments += 'M' + point(t);
        for (let p = t + 2; p < end; p += 2) segments += 'L' + point(p);
        segments += 'L' + point(end);
      }
      t = end;
    }
    return tag.replace(/ (?:d|[xy][12]|stroke-dasharray)="[^"]*"/g, '')
      .replace(/^<\w+/, '<path d="' + segments + '"');
  });
}

try {
  const text = readFileSync(0, 'utf8');
  const requested = process.argv[2] || 'default';
  const native = !Object.hasOwn(presets, requested);
  let preset = native ? null : presets[requested];
  if (preset) {
    // A diagram's own theme must also replace a preset's palette variables.
    const { config } = await mermaid.parse(text);
    if (config.theme || Object.values(config).some(v => v?.theme)) preset = null;
  }
  const options = { config: preset || { theme: native ? requested : 'default' } };
  const prepared = await mermaid.prepare(text, options);
  const theme = preset ? requested : prepared.config.theme;
  const { svg, diagramType, warnings } = await mermaid.render('mdreport', text, options);
  if (warnings.some(w => w.code === 'THEME_UNAVAILABLE')) {
    throw new Error('图内主题不可用，请在 Mermaid 源码中使用官方主题名');
  }
  let output = theme === 'colorful' ? colorNodes(svg) : svg;
  // MuPDF cannot paint the gradient stroke used for neo node borders.
  if (theme === 'neo' || theme === 'neo-dark') {
    output = output.replaceAll('stroke="url(#mdreport-gradient)"',
      theme === 'neo' ? 'stroke="#0042eb"' : 'stroke="#9ab4ff"');
  }
  process.stdout.write(JSON.stringify({ svg: dashedEdges(output), diagramType, theme }));
} catch (err) {
  const { code, line, column } = err;
  process.stdout.write(JSON.stringify({ error: err.shortMessage || err.message, code, line, column }));
}
