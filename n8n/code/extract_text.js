// Turn fetched HTML/RSS into short plain-text documents, keeping each document's URL.
// Fetch failures become research notes instead of failing the run.
const PAGE_CHAR_LIMIT = 6000; // ~1.5k tokens per page keeps the whole evidence pack ~40k tokens
const HEAD_CHARS = 4000; // when a page is longer, keep its opening plus the passages that matter
const NEWS_ITEMS = 5;
const NEWS_SCANNED = 20; // RSS items examined to find NEWS_ITEMS that are really about the company
// Lines that usually carry pricing/packaging facts. Long pages (often a homepage with an
// in-page #pricing section) would otherwise lose them to truncation.
const PRICING_SIGNAL = /[$€£]\s?\d|\d\s?(?:usd|eur|gbp)\b|per (?:month|year|user|seat)|\/(?:mo|month|yr|year)\b|pricing|free (?:trial|plan|tier)|billed (?:monthly|yearly|annually)/i;
const plans = $('Discover pages').all();

const decode = (s) => String(s)
  .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1')
  .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
  .replace(/&quot;/g, '"').replace(/&#39;|&#x27;|&apos;/g, "'")
  .replace(/&#(\d+);/g, (_, n) => String.fromCharCode(Number(n)));

function htmlToText(html) {
  const title = (html.match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1] || '';
  const description = (html.match(/<meta[^>]+name=["']description["'][^>]*content=["']([^"']*)["']/i) || [])[1] || '';
  const body = html
    .replace(/<(script|style|noscript|svg|template|iframe)[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<(br|\/p|\/div|\/li|\/h\d|\/tr)[^>]*>/gi, '\n')
    .replace(/<[^>]+>/g, ' ');
  const text = decode(body).split('\n').map((l) => l.replace(/\s+/g, ' ').trim()).filter(Boolean).join('\n');
  return { title: decode(title).trim(), text: [decode(description).trim(), text].filter(Boolean).join('\n') };
}

// Keep the opening of a long page, then the passages around pricing signals, within the limit.
function excerpt(text) {
  if (text.length <= PAGE_CHAR_LIMIT) return text;
  const lines = text.slice(HEAD_CHARS).split('\n');
  const keep = new Set();
  lines.forEach((line, i) => {
    if (PRICING_SIGNAL.test(line)) for (let j = Math.max(0, i - 2); j <= i + 2; j++) keep.add(j);
  });
  const rest = [...keep].filter((i) => i < lines.length).sort((a, b) => a - b).map((i) => lines[i]);
  const budget = PAGE_CHAR_LIMIT - HEAD_CHARS;
  const tail = rest.length ? rest.join('\n').slice(0, budget) : text.slice(HEAD_CHARS, PAGE_CHAR_LIMIT);
  return `${text.slice(0, HEAD_CHARS)}\n[...]\n${tail}`;
}

// Google News matches the company name anywhere in an article, which brings in unrelated
// stories that merely mention it. Keep only items whose headline names the company.
function isAboutCompany(headline, company) {
  const title = headline.replace(/\s+-\s+[^-]+$/, ''); // drop the " - Publisher" suffix
  return title.includes(company);
}

function rssItems(xml, company) {
  return [...String(xml).matchAll(/<item>([\s\S]*?)<\/item>/g)].slice(0, NEWS_SCANNED).map(([, item]) => {
    const field = (name) => decode((item.match(new RegExp(`<${name}[^>]*>([\\s\\S]*?)</${name}>`)) || [])[1] || '').trim();
    return { title: field('title'), url: field('link'), date: field('pubDate') };
  }).filter((news) => isAboutCompany(news.title, company)).slice(0, NEWS_ITEMS);
}

const docs = [];
const seen = new Set();
const addDoc = (doc) => {
  if (doc.url && !seen.has(doc.url)) { seen.add(doc.url); docs.push(doc); }
};
const notes = new Set(plans.flatMap((p) => p.json.notes));

$input.all().forEach((item, index) => {
  const plan = plans[item.pairedItem?.item ?? index].json;
  const status = item.json.statusCode ?? 0;
  const body = typeof item.json.data === 'string' ? item.json.data : ''; // fullResponse puts the body in `data`

  if (status !== 200 || !body) {
    if (!plan.guessed) notes.add(`${plan.company}: could not retrieve ${plan.url} (HTTP ${status || 'error'}).`);
    return;
  }
  if (plan.kind === 'news') {
    const items = rssItems(body, plan.company);
    if (!items.length) notes.add(`${plan.company}: no recent news headlines naming the company.`);
    for (const news of items) {
      addDoc({ company: plan.company, kind: 'news', url: news.url, title: news.title, text: `${news.date}: ${news.title}` });
    }
    return;
  }
  const { title, text } = htmlToText(body);
  if (text.length < 200) {
    notes.add(`${plan.company}: little readable text at ${plan.url} (likely rendered by JavaScript).`);
    return;
  }
  addDoc({ company: plan.company, kind: 'website', url: plan.url, title, text: excerpt(text) });
});

return [{ json: { docs, research_notes: [...notes] } }];
