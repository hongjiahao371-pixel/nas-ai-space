"""High-confidence visual match on a small set of already authorized results."""
from PIL import Image, ImageChops, ImageOps, ImageStat

from app.services.scanner import indexed_source_path


def prefer_reference(reference, results, files, settings):
    """Refine an image query without adding candidates or changing semantic scores."""
    if len(results) < 2:
        return
    with Image.open(reference) as query:
        if min(query.size) < 32:
            return
        aspect = query.width / query.height
        signature = query.convert('RGB').resize((32, 32), Image.Resampling.BOX)
    if max(ImageStat.Stat(signature).stddev) < 12:
        return
    matches = []
    for rank, item in enumerate(results[:5]):
        row = files[item['id']]
        if row['kind'] != 'image' or row['size'] > 12 * 1024 * 1024:
            continue
        try:
            path = indexed_source_path(settings, row)
            with Image.open(path, formats=('PNG', 'JPEG', 'WEBP')) as original:
                if original.width * original.height > 16_000_000:
                    continue
                original.draft('RGB', (384, 384))
                photo = ImageOps.exif_transpose(original).convert('RGB')
            photo.thumbnail((384, 384))
            # Compare full frame and common central crops. Require a strong pixel
            # match; related subjects and ties should retain their semantic order.
            w, h = photo.size
            fit = min(w / aspect, h)
            distances = []
            for scale in (1, .95, .9, .875, .8, .75, .7, .625, .5):
                dx, dy = fit * aspect * scale / 2, fit * scale / 2
                box = (max(0, w/2-dx), max(0, h/2-dy), min(w, w/2+dx), min(h, h/2+dy))
                small = photo.resize(signature.size, Image.Resampling.BOX, box)
                difference = ImageChops.difference(signature, small)
                distances.append(sum(ImageStat.Stat(difference).mean) / 3)
                if rank == 0 and distances[-1] <= 1:
                    # Keep an already strong first hit without opening more originals.
                    return
            matches.append((min(distances), rank))
        except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
            continue
    matches.sort()
    if matches and matches[0][0] < 7 and (len(matches) == 1 or matches[1][0] - matches[0][0] > 1):
        best = results.pop(matches[0][1])
        best['sources'] = [*best['sources'], '画面匹配']
        results.insert(0, best)
