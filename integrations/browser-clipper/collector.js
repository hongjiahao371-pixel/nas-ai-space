globalThis.NASCollector = (() => {
function readPageMaterials() {
  const interstitial = {
    'pc-frequent-pro.pf.jd.com':'京东', 'passport.jd.com':'京东',
    'login.taobao.com':'淘宝', 'login.tmall.com':'天猫', 'passport.bilibili.com':'哔哩哔哩',
  }[location.hostname];
  if (interstitial) return {url:location.href,site:interstitial,items:[],unavailable:true,discardPrevious:true,
    blocked:true,reason:'当前是登录或访问限制页，已停止采集。请在正常作品详情页重试。'};
  const platforms = [
    { hosts: ['douyin.com'], name: '抖音', path: /^\/(?:video|note)\/\d+\/?$/, root: '[data-e2e="video-detail"], [data-e2e="video-player"], [data-e2e="feed-active-video"], main', images: 'img' },
    { hosts: ['xiaohongshu.com'], name: '小红书', path: /^\/(explore|discovery\/item)\/[a-f0-9]+\/?$/i, root: '#noteContainer, [class*="note-detail"], main', images: '[class*="slider"] img, [class*="carousel"] img' },
    { hosts: ['pinterest.com'], name: 'Pinterest', path: /^\/pin\/(?:[^/]+-)?(\d+)\/?$/, root: '[data-test-id="pin-closeup"]', images: '[data-test-id="pin-closeup-image"] img, img[data-test-id="pin-closeup-image"]' },
    { hosts: ['m.weibo.cn'], name: '微博', path: /^\/(?:(?:detail|status)|\d+)\/([A-Za-z0-9]+)\/?$/, root: '.lite-page-wrap .main > .f-weibo' },
    { hosts: ['weibo.com'], name: '微博', path: /^\/(?:(?:\d+\/)?detail\/\d+|\d+\/[A-Za-z0-9]+)\/?$/, root: 'article, main', images: '[class*="picture"] img, img[class*="woo-picture"]' },
    { hosts: ['x.com', 'twitter.com'], name: 'X', path: /^\/(?:[\w]+|i\/web)\/status\/\d+(?:\/(?:photo|video)\/\d+)?\/?$/, root: 'article[data-testid="tweet"]', images: '[data-testid="tweetPhoto"] img' },
    { hosts: ['instagram.com'], name: 'Instagram', path: /^\/(p|reel|tv)\/[\w-]+\/?$/, root: 'main article, article', images: 'img[srcset], img[alt]' },
  ];
  const platform = platforms.find(item => item.hosts.some(host => location.hostname === host || location.hostname.endsWith('.' + host)));
  if (platform && !platform.path.test(location.pathname)) return { site: platform.name, invalid: true };
  const candidates = new Map();
  function addCandidate(value, name, kind, poster = '') {
    if (!value || candidates.size >= 500) return;
    try {
      const url = new URL(value, document.baseURI);
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || candidates.has(url.href)) return;
      if (kind === 'video' && /\.(m3u8|mpd)(?:$|\/)/i.test(url.pathname)) return;
      const posterUrl = poster ? new URL(poster, document.baseURI) : null;
      const safePoster = posterUrl && ['http:', 'https:'].includes(posterUrl.protocol) && !posterUrl.username && !posterUrl.password ? posterUrl.href : '';
      candidates.set(url.href, { url: url.href, poster: safePoster, kind: kind === 'image' && /\.svg$/i.test(url.pathname) ? 'svg' : kind, name: String(name || url.pathname.split('/').pop() || '网页图片').slice(0, 100) });
    } catch {}
  }
  function visible(node) {
    return node.getClientRects().length > 0 && (!node.checkVisibility ||
      node.checkVisibility({checkOpacity:true, checkVisibilityCSS:true}));
  }
  // Accept only a larger, already-loaded rendition of this exact photo.
  // Never guess an original URL or enumerate a gallery outside the current work.
  function photoRendition(image, site) {
    const initial = image.currentSrc || image.src;
    if (!initial || !image.naturalWidth) return initial;
    function identity(src) {
      try {
        const url = new URL(src);
        if (url.protocol !== 'https:' || url.username || url.password || url.port) return null;
        if (site === 'X' && url.hostname === 'pbs.twimg.com') {
          return /^\/media\/([a-zA-Z0-9_-]+)(?:\.(?:jpg|webp|png|jpeg))?$/.exec(url.pathname)?.[1];
        }
        if (site === 'Pinterest' && url.hostname === 'i.pinimg.com') {
          return /^\/(?:originals|\d+x(?:\d+)?(?:_[a-z]+)?)\/((?:[a-f0-9]{2}\/){3}[a-f0-9]{16,}\.[a-z0-9]+)$/i.exec(url.pathname)?.[1];
        }
      } catch {}
      return null;
    }
    const key = identity(initial);
    if (!key) return initial;
    const viewers = site === 'X' ? '[role="dialog"] [data-testid="tweetPhoto"] img' :
      '[role="dialog"] [data-test-id="pin-closeup-image"] img, [role="dialog"] img[data-test-id="pin-closeup-image"]';
    let best = image;
    for (const node of document.querySelectorAll(viewers)) {
      if (!node.complete || node.naturalWidth <= best.naturalWidth || !visible(node) ||
          node.closest('[aria-hidden="true"],[inert],aside,blockquote,[data-testid="quoteTweet"],[data-test-id*="recommend"]')) continue;
      if (identity(node.currentSrc || node.src) === key) best = node;
    }
    return best.currentSrc || best.src;
  }
  // Scope collection to the displayed work. Do not borrow metadata from
  // the previous route, a recommendation, or a sign-in interstitial.
  const shops = {
    'item.jd.com':['京东','#preview, #spec-n1, #spec-list, .preview-wrap'],
    'item.taobao.com':['淘宝','[class*="PicGallery"], [class*="picGallery"], #J_UlThumb, #J_ImgBooth'],
    'detail.tmall.com':['天猫','[class*="PicGallery"], [class*="picGallery"], #J_UlThumb, #J_ImgBooth'],
  };
  const shop = Object.hasOwn(shops,location.hostname) && shops[location.hostname];
  const bili = /^(?:www\.)?bilibili\.com$/.test(location.hostname) && location.pathname.startsWith('/video/');
  const scoped = ['小红书','Instagram','微博'].includes(platform?.name) && location.hostname !== 'm.weibo.cn';
  // A visible sign-in layer can leave the previous post's media in the DOM.
  // Do not inspect form values or collect anything behind that layer.
  const gateSite = shop?.[0] || (bili ? '哔哩哔哩' : platform?.name);
  if (gateSite || document.querySelector('[role="dialog"] input[type="password"], dialog[open] input[type="password"]')) {
    const gates = document.querySelectorAll([
      'input[type="password"]', '[role="dialog"] [class*="login"]',
      '[role="dialog"] form[action*="/login"]', '[aria-modal="true"] form[action*="/signin"]',
      '[data-test-id="login-modal-redesign"]', '[data-test-id="fullPageSignupModal"]',
      '[role="dialog"][aria-label*="登录"]', '[role="dialog"][aria-label*="sign in" i]',
      '[role="dialog"][aria-label*="log in" i]', '[role="dialog"][data-testid="loginDialog"]',
    ].join(','));
    if ([...gates].some(visible)) return {site:gateSite || '', url:location.href, items:[], blocked:true,
      unavailable:true, discardPrevious:true, reason:'原网页显示登录窗口，采集已暂停。'};
  }
  if (shop || bili || scoped) {
    const site = shop ? shop[0] : bili ? '哔哩哔哩' : platform.name;
    const idOf = url => {
      if (!['http:','https:'].includes(url.protocol) || url.username || url.password ||
          url.hostname.replace(/^www\./,'') !== location.hostname.replace(/^www\./,'')) return '';
      if (shop && site !== '京东') {
        const ids = url.searchParams.getAll('id');
        return url.pathname === '/item.htm' && ids.length === 1 && /^\d+$/.test(ids[0]) ? ids[0] : '';
      }
      if (shop) return /^\/(\d+)\.html$/.exec(url.pathname)?.[1] || '';
      if (bili) return /^\/video\/(BV[\da-zA-Z]+|av\d+)\/?$/.exec(url.pathname)?.[1] || '';
      if (!platform.path.test(url.pathname)) return '';
      return url.pathname.split('/').filter(Boolean).pop();
    };
    const id = idOf(new URL(location.href));
    if (!id) return {site,invalid:true};
    const sourceUrl = location.origin + location.pathname + (shop && site!=='京东' ? '?id='+id : '');
    const unavailable = () => ({url:location.href,site,items:[],unavailable:true,discardPrevious:true,
      reason:'当前作品尚未显示可保存的素材。请核对详情页后重新扫描，或选择已获授权的本机文件。'});
    for (const meta of document.querySelectorAll('link[rel~=canonical][href],meta[property="og:url"][content]')) {
      try { if (idOf(new URL(meta.href || meta.content,location.href)) !== id) return unavailable(); }
      catch { return unavailable(); }
    }
    const excluded = 'aside,nav,footer,header,blockquote,[hidden],[inert],[aria-hidden=true],[class*="avatar" i],[class*="recommend" i],[class*="comment" i],[class*="repost" i],[class*="related" i]';
    const rootSelector = shop ? shop[1] : bili ? '#bilibili-player, #bplayer, .bpx-player-container' : platform.root;
    let roots = [...document.querySelectorAll(rootSelector)].filter(n=>!n.closest(excluded));
    if (shop || bili) roots = roots.filter(n=>!roots.some(other=>other!==n && other.contains(n)));
    else {
      const article = roots.filter(n=>!n.matches('main'));
      if (article.length) roots = article.filter(n=>!article.some(parent=>parent!==n && parent.contains(n)));
      const key = node => node.dataset.noteId || node.dataset.shortcode || node.dataset.mid ||
        [...node.querySelectorAll('a[href]')].filter(a=>a.querySelector('time') && !a.closest(excluded))
          .map(a=>idOf(new URL(a.href,location.href))).find(Boolean) || '';
      if (roots.some(key)) roots = roots.filter(n=>key(n)===id);
    }
    if (!roots.length || (!shop && roots.length!==1)) return unavailable();
    const owns = (node,root) => {
      if (!visible(node) || node.closest(excluded)) return false;
      if (node.closest('article') && node.closest('article')!==root && root.contains(node.closest('article'))) return false;
      const link = node.closest('a[href]');
      if (link) {
        try { if (idOf(new URL(link.href,location.href))!==id) return false; }
        catch { return false; }
      }
      return true;
    };
    for (const root of roots) {
      const images = shop ? (root.matches('img') ? [root] : root.querySelectorAll('img')) :
        bili ? root.querySelectorAll('.bpx-player-video-poster img') : root.querySelectorAll(platform.images);
      for (const img of images) {
        if (!owns(img,root) || (img.naturalWidth && img.naturalWidth<48)) continue;
        addCandidate(img.currentSrc || img.src,img.alt || document.title,'image');
      }
      for (const video of root.querySelectorAll('video')) {
        if (!owns(video,root)) continue;
        addCandidate(video.poster,document.title+' · 封面','image');
        addCandidate(video.currentSrc || video.src || video.querySelector('source[type="video/mp4"]')?.src,document.title,'video',video.poster);
      }
    }
    // Bilibili often uses blob playback. Only expose the declared cover when both
    // the work identity and the player are present. Never derive a stream URL.
    if (bili && !candidates.size && document.querySelector('meta[property="og:url"][content]') &&
        roots.some(root => [...root.querySelectorAll("video")].some(video => owns(video,root)))) {
      const covers = document.querySelectorAll('meta[property="og:image"][content]');
      if (covers.length === 1) {
        try {
          const cover = new URL(covers[0].content, location.href);
          if (cover.protocol==='https:' && !cover.port && /^i[0-9]+\.hdslb\.com$/.test(cover.hostname) &&
              /^\/bfs\/archive\/[a-f0-9]{32,64}\.(?:jpg|jpeg|png|webp)(?:@[a-z0-9_.,-]+)?$/i.test(cover.pathname))
            addCandidate(cover.href, document.title+' · 封面','image');
        } catch {}
      }
    }
    if (!candidates.size) return unavailable();
    const author = roots[0].querySelector('[data-author], .author-name, .username')?.textContent?.trim().slice(0,120) || '';
    return {site,url:location.href,sourceUrl,items:[...candidates.values()],author,prompt:''};
  }
  if (location.hostname === 'm.weibo.cn') {
    const id = platform.path.exec(location.pathname)[1];
    const unavailable = () => ({url:location.href, site:platform.name, items:[], unavailable:true,
      discardPrevious:true, reason:'尚未找到这条微博的图片或视频。请打开微博正文，等素材显示后重新扫描。'});
    const canonical = document.querySelector('link[rel~="canonical"][href]');
    let sourceUrl;
    if (canonical) {
      let url;
      try {url=new URL(canonical.href);} catch {return unavailable();}
      if (!['http:','https:'].includes(url.protocol) || url.username || url.password) return unavailable();
      if (!['weibo.com','www.weibo.com','m.weibo.cn'].includes(url.hostname) ||
          platform.path.exec(url.pathname)?.[1] !== id) return unavailable();
      sourceUrl=url.origin+url.pathname;
    }
    const cards = [...document.querySelectorAll(platform.root)].filter(visible);
    const matched = cards.filter(card => card.getAttribute('data-id') === id);
    const card = matched.length === 1 ? matched[0] :
      cards.length === 1 && !cards[0].hasAttribute('data-id') ? cards[0] : null;
    const article = card?.querySelector(':scope > article.weibo-main');
    if (!article) return unavailable();
    const owns = node => visible(node) && node.closest('article.weibo-main') === article &&
      !node.closest('blockquote, aside, footer, header, .weibo-rp, .weibo-repost, .comment-content, [aria-hidden="true"], [inert]');
    const title = article.querySelector('.weibo-og .weibo-text')?.textContent.trim() || '微博正文';
    const author = card.querySelector(':scope > .card-wrap header.weibo-top h3, :scope > header.weibo-top h3')?.textContent.trim() || '';
    // The viewer can preload several posts. Only substitute a loaded, larger rendition of a photo already in this post.
    const viewer = new Map();
    function photoKey(value) {
      try {
        const url = new URL(value);
        if (url.protocol !== 'https:' || !/(^|\.)sinaimg\.cn$/.test(url.hostname) || url.username || url.password) return null;
        const file = url.pathname.split('/').pop();
        return /^[a-z0-9]{16,90}\.(?:jpe?g|png|gif|webp)$/i.test(file) ? url.hostname+'/'+file : null;
      } catch {return null;}
    }
    for (const photo of document.querySelectorAll('.pswp--open img.pswp__img:not(.pswp__img--placeholder)')) {
      const url = photo.currentSrc || photo.src;
      const key = photoKey(url);
      if (key && visible(photo) && photo.complete && photo.naturalWidth > (viewer.get(key)?.width || 0))
        viewer.set(key,{url,width:photo.naturalWidth});
    }
    for (const photo of article.querySelectorAll('.weibo-og .weibo-media img')) {
      if (!owns(photo)) continue;
      const url = photo.currentSrc || photo.src, large = viewer.get(photoKey(url));
      addCandidate(large && large.width > photo.naturalWidth ? large.url : url, photo.alt || title, 'image');
    }
    for (const video of article.querySelectorAll('.weibo-og video')) {
      if (!owns(video)) continue;
      addCandidate(video.poster, title + ' · 封面', 'image');
      addCandidate(video.currentSrc || video.src || video.querySelector('source[type="video/mp4"]')?.src, title, 'video', video.poster);
    }
    if (!candidates.size) return unavailable();
    return {url:location.href, sourceUrl, site:platform.name, author:author.slice(0,120), prompt:'', items:[...candidates.values()]};
  }
  if (platform?.name === 'Pinterest') {
    const pinId = platform.path.exec(location.pathname)[1];
    const unavailable = () => ({url:location.href, site:platform.name, items:[], unavailable:true,
      discardPrevious:true, reason:'尚未找到当前 Pin 的素材。请打开作品详情，等图片或视频显示后重新扫描。'});
    function linkedPin(value) {
      try {
        const url = new URL(value, document.baseURI);
        if (url.username || url.password || !['http:','https:'].includes(url.protocol) || !/(^|\.)pinterest\.com$/.test(url.hostname)) return null;
        return platform.path.exec(url.pathname)?.[1] || null;
      } catch { return null; }
    }
    const identities = [...document.querySelectorAll('link[rel~="canonical"][href], meta[property="og:url"][content]')]
      .map(node => node.getAttribute('href') || node.getAttribute('content')).filter(Boolean);
    if (identities.some(value => linkedPin(value) !== pinId)) return unavailable();

    function belongs(node) {
      if (!visible(node) || node.closest('aside, nav, footer, [hidden], [inert], [aria-hidden="true"], [data-test-id*="recommend"], [data-test-id*="related"], [data-test-id="pin-grid"]')) return false;
      const owner = node.closest('[data-pin-id]')?.getAttribute('data-pin-id');
      if (owner && owner !== pinId) return false;
      const link = node.closest('a[href]');
      const otherPin = link && linkedPin(link.href);
      return !otherPin || otherPin === pinId;
    }
    const details = [...document.querySelectorAll(platform.root)].filter(visible);
    const matched = details.filter(node => node.closest('[data-pin-id]')?.getAttribute('data-pin-id') === pinId);
    let root;
    if (details.length) {
      root = matched.length === 1 ? matched[0] : details.length === 1 && belongs(details[0]) ? details[0] : null;
    } else {
      const heroes = [...document.querySelectorAll('[data-test-id="pin-closeup-image"]')].filter(belongs);
      if (heroes.length === 1) root = heroes[0];
    }
    if (!root || !belongs(root)) return unavailable();
    const owns = node => belongs(node) && (!details.length || node.closest(platform.root) === root);
    const images = root.matches('img') ? [root] : [...root.querySelectorAll(platform.images)];
    for (const image of images.filter(owns)) addCandidate(photoRendition(image, 'Pinterest'), image.alt || image.title, 'image');
    for (const video of [...root.querySelectorAll('video')].filter(owns)) {
      addCandidate(video.poster, document.title + ' · 封面', 'image');
      const source = video.currentSrc || video.src || video.querySelector('source[type="video/mp4"]')?.src;
      addCandidate(source, document.title, 'video', video.poster);
    }
    if (!candidates.size) return unavailable();
    const promptNode = [root, ...root.querySelectorAll('[data-prompt]')].find(node => node.hasAttribute('data-prompt') && owns(node));
    const pagePrompt = identities.length ? document.head.querySelector('meta[name="prompt"], meta[property="ai:prompt"]')?.content : '';
    const author = identities.length ? document.head.querySelector('meta[name="author"], meta[property="article:author"], meta[name="twitter:creator"]')?.content : '';
    return {url:location.href, site:platform.name, items:[...candidates.values()],
      author:(author || '').trim().slice(0,120), prompt:(promptNode?.dataset.prompt || pagePrompt || '').trim().slice(0,400)};
  }
  const roots = platform ? [...document.querySelectorAll(platform.root)] : [];
  const isX = platform?.name === 'X';
  const isDouyin = platform?.name === '抖音';
  const workId = location.pathname.split('/')[2];
  function douyinPost() {
    const details = roots.filter(root => root.matches('[data-e2e="video-detail"]'));
    if (details.length) {
      const matches = details.filter(root => root.dataset.awemeId === workId);
      if (matches.length === 1) return matches[0];
      return details.length === 1 && !details[0].dataset.awemeId ? details[0] : null;
    }
    const players = roots.filter(root => !root.matches('main') && !root.closest('aside, header, nav'));
    if (players.length) return players.length === 1 ? players[0] : null;
    return roots.length === 1 && roots[0].matches('main') ? roots[0] : null;
  }
  const statusId = value => {
    try {
      const url = new URL(value, document.baseURI);
      return /^(?:www\.)?(?:x\.com|twitter\.com)$/.test(url.hostname) && /^\/(?:[\w]+|i\/web)\/status\/(\d+)(?:\/|$)/.exec(url.pathname)?.[1] || '';
    } catch { return ''; }
  };
  const targetId = isX ? statusId(location.href) : '';
  const inQuotedCard = (node, root) => {
    if (node.closest('[data-testid="quoteTweet"], [data-testid="card.wrapper"], blockquote')) return true;
    for (let parent = node.parentElement; parent && parent !== root; parent = parent.parentElement) {
      if (parent.matches('[role="link"]') && parent.querySelector('[data-testid="User-Name"]')) return true;
    }
    return false;
  };
  // A quoted/recommended post may link to the target. Only the article's own
  // timestamp identifies its post; never fall back to the first article.
  const ownPermalink = root => [...root.querySelectorAll('a[href*="/status/"]')].find(link =>
    link.querySelector('time') && link.closest('article[data-testid="tweet"]') === root &&
    !inQuotedCard(link, root));
  const post = isX ? roots.find(root => statusId(ownPermalink(root)?.href) === targetId && targetId) : isDouyin ? douyinPost() : roots[0];
  if ((isX || isDouyin) && !post) return { url: location.href, site: platform.name, unavailable: true, discardPrevious:true,
    reason: '尚未找到当前作品的正文，请等待加载完成后重新扫描；不会采集推荐或引用的其他作品。', items: [] };
  const belongsToPost = node => {
    if (isDouyin) {
      if (node.closest('aside, header, nav, [data-e2e*="recommend"], [data-e2e*="comment"], [data-e2e*="avatar"]')) return false;
      const link = node.closest('a[href]');
      if (link) {
        const href = new URL(link.href, document.baseURI);
        if (href.origin !== location.origin || href.pathname.replace(/\/$/, '') !== location.pathname.replace(/\/$/, '')) return false;
      }
      const nested = node.closest('[data-e2e="video-detail"]');
      return !nested || nested === post;
    }
    if (!isX) return true;
    if (node.closest('article[data-testid="tweet"]') !== post || inQuotedCard(node, post)) return false;
    for (let parent = node.parentElement; parent && parent !== post; parent = parent.parentElement) {
      if (parent.matches('a[href*="/status/"]') && statusId(parent.href) !== targetId) return false;
    }
    return true;
  };
  const meta = selector => document.querySelector(selector)?.content || '';
  const cover = meta('meta[property="og:image"],meta[name="twitter:image"]');
  const title = (isX ? post.querySelector('[data-testid="tweetText"]')?.textContent : meta('meta[property="og:title"]') || document.title) || '网页素材';
  const author = isX ? '@' + new URL(ownPermalink(post).href).pathname.split('/')[1] :
    platform ? meta('meta[name="author"],meta[property="article:author"],meta[name="twitter:creator"]') : '';
  const playerRoots = isDouyin && post.matches('[data-e2e="video-detail"]') ?
    [...post.querySelectorAll('[data-e2e="player-container"]')].filter(belongsToPost) : [];
  const hasPlayer = playerRoots.length > 0;
  const mediaRoot = hasPlayer ? playerRoots[0] : post;
  if (playerRoots.length > 1) return { url: location.href, site: platform.name, unavailable: true, discardPrevious:true,
    reason: '当前页面含有多个作品播放器，请打开单个作品后重试。', items: [] };
  const images = hasPlayer && location.pathname.startsWith('/video/') ? [] : platform ? (post ? [...post.querySelectorAll(platform.images)].filter(belongsToPost) : []) : [...document.images];
  if (!isX && !isDouyin) addCandidate(cover, platform ? title + ' · 封面' : '网页封面', 'image');
  for (const image of images) addCandidate(isX ? photoRendition(image, 'X') : image.currentSrc || image.src, image.alt || image.title, 'image');
  {
    const ogVideo = meta('meta[property="og:video:secure_url"],meta[property="og:video:url"],meta[property="og:video"]');
    const ogType = meta('meta[property="og:video:type"]');
    if (!isX && !isDouyin && (ogType === 'video/mp4' || /\.mp4(?:$|\?)/i.test(ogVideo))) addCandidate(ogVideo, title, 'video');
    for (const video of (platform ? mediaRoot : document)?.querySelectorAll('video') || []) {
      if (!belongsToPost(video)) continue;
      addCandidate(video.poster, title + ' · 封面', 'image');
      addCandidate(video.currentSrc || video.src, title, 'video', video.poster);
      if (isDouyin) continue; // Use the selected stream exposed by the player.
      for (const source of video.querySelectorAll('source[type="video/mp4"]')) addCandidate(source.src, title, 'video');
    }
    for (const script of (isX || isDouyin ? [] : [...document.querySelectorAll('script[type="application/ld+json"]')].slice(0, 8))) {
      if (script.textContent.length > 200000) continue;
      try {
        const data = JSON.parse(script.textContent);
        const nodes = Array.isArray(data) ? data : [data, ...(Array.isArray(data?.['@graph']) ? data['@graph'] : [])];
        for (const node of nodes.slice(0, 30)) {
          if (node?.['@type'] !== 'VideoObject' || !(node.contentUrl && /\.mp4(?:$|\?)/i.test(node.contentUrl))) continue;
          addCandidate(node.contentUrl, node.name || title, 'video');
        }
      } catch {}
    }
  }
  const promptElement = document.querySelector('meta[name="prompt"],meta[property="ai:prompt"],[data-prompt]');
  const prompt = isX ? '' : promptElement?.content || promptElement?.dataset?.prompt || '';
  return { url: location.href, site: platform?.name || '', author: author.trim().slice(0, 120),
    prompt: String(prompt).trim().slice(0, 400), items: [...candidates.values()] };
}


// Runs only in the requested tab's isolated world; it never follows links or submits forms.
function collectionScrollStep(action, expectedUrl, position) {
  if (location.href !== expectedUrl && action!=='restore') throw new Error('网页已切换，请重新扫描');
  const key='__nasCollectionScroll';
  let state=globalThis[key];
  if(action==='begin') {
    if(state) throw new Error('当前网页已有滚动采集任务');
    const host=document.createElement('div');
    host.style.cssText='position:fixed;right:20px;bottom:20px;z-index:2147483647';
    const root=host.attachShadow({mode:'closed'}),button=document.createElement('button');
    button.style.cssText='background:#202d40;color:white;border:1px solid #526781;border-radius:10px;padding:12px 18px;font:14px system-ui;cursor:pointer;box-shadow:0 4px 24px #0004';
    button.textContent='正在滚动采集 · 点击或按 Esc 停止';root.append(button);document.documentElement.append(host);
    state={host,controller:new AbortController(),cancelled:false};globalThis[key]=state;
    button.addEventListener('click',()=>{state.cancelled=true;button.textContent='正在停止…';});
    document.addEventListener('keydown',event=>{if(event.key==='Escape')state.cancelled=true;},{capture:true,signal:state.controller.signal});
  }
  if(action==='restore') {state?.controller.abort();state?.host.remove();delete globalThis[key];}
  if(action==='scroll'||(action==='restore'&&location.href===expectedUrl)) window.scrollTo({left:position.x,top:position.y,behavior:'instant'});
  return {x:scrollX,y:scrollY,height:document.documentElement.scrollHeight,viewport:innerHeight,cancelled:Boolean(state?.cancelled)};
}
return {readPageMaterials, collectionScrollStep};
})();
