import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { setTimeout as sleep } from 'node:timers/promises';
import { crc32, deflateSync } from 'node:zlib';

function png(width, height) {
    const chunk = (type, data = Buffer.alloc(0)) => {
        const name = Buffer.from(type);
        const length = Buffer.alloc(4);
        const checksum = Buffer.alloc(4);
        length.writeUInt32BE(data.length);
        checksum.writeUInt32BE(crc32(Buffer.concat([name, data])));
        return Buffer.concat([length, name, data, checksum]);
    };
    const header = Buffer.alloc(13);
    header.writeUInt32BE(width);
    header.writeUInt32BE(height, 4);
    header.set([8, 6], 8);
    const pixels = Buffer.alloc((width * 4 + 1) * height);
    for (let row = 0; row < height; ++row) {
        for (let column = 0; column < width; ++column) {
            pixels.set([20, 120, 210, column === 0 ? 96 : 255], row * (width * 4 + 1) + 1 + column * 4);
        }
    }
    return Buffer.concat([
        Buffer.from('89504e470d0a1a0a', 'hex'),
        chunk('IHDR', header),
        chunk('IDAT', deflateSync(pixels)),
        chunk('IEND'),
    ]);
}

function bitmap(width, height) {
    const rowSize = (width * 3 + 3) & ~3;
    const data = Buffer.alloc(54 + rowSize * height, 92);
    data.fill(0, 0, 54);
    data.write('BM');
    data.writeUInt32LE(data.length, 2);
    data.writeUInt32LE(54, 10);
    data.writeUInt32LE(40, 14);
    data.writeInt32LE(width, 18);
    data.writeInt32LE(height, 22);
    data.writeUInt16LE(1, 26);
    data.writeUInt16LE(24, 28);
    data.writeUInt32LE(data.length - 54, 34);
    return data;
}

const smallPng = png(64, 48);
const largePng = png(128, 96);
const mediumBmp = bitmap(1024, 1024);
const largeBmp = bitmap(4096, 8192);
const stats = { ranges: 0, resumed: 0, deniedKey: 0, concurrent: 0, peakConcurrent: 0, requests: {} };
const openLicense = '<link rel="license" href="https://creativecommons.org/publicdomain/zero/1.0/">';

function response(req, res, status, type, body, headers = {}) {
    const bytes = Buffer.isBuffer(body) ? body : Buffer.from(body);
    res.writeHead(status, { 'Content-Type': type, 'Content-Length': bytes.length, ...headers });
    res.end(req.method === 'HEAD' ? undefined : bytes);
}

function file(req, res, type, bytes, headers = {}) {
    const range = /^bytes=(\d+)-(\d*)$/.exec(req.headers.range ?? '');
    if (!range || req.method === 'HEAD') {
        return response(req, res, 200, type, bytes, headers);
    }
    ++stats.ranges;
    const first = Number(range[1]);
    const last = Math.min(bytes.length - 1, range[2] ? Number(range[2]) : bytes.length - 1);
    if (first > last) {
        return response(req, res, 416, 'text/plain', 'range not satisfiable');
    }
    response(req, res, 206, type, bytes.subarray(first, last + 1),
        { 'Content-Range': 'bytes ' + first + '-' + last + '/' + bytes.length, ...headers });
}

const fixture = http.createServer(async (req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    const path = url.pathname;
    stats.requests[path] = (stats.requests[path] ?? 0) + 1;
    try {
        if (path === '/stats') {
            return response(req, res, 200, 'application/json', JSON.stringify(stats));
        }
        if (['/direct.png', '/photo.png', '/other.png', '/logo.png'].includes(path)) {
            return file(req, res, 'image/png', smallPng);
        }
        if (path === '/photo-large.png') {
            return file(req, res, 'image/png', largePng);
        }
        if (path === '/signed') {
            return req.url.endsWith('?media=a%2Fb%2Bc&v=1')
                ? file(req, res, 'application/octet-stream', smallPng,
                    { 'Content-Disposition': "attachment; filename*=UTF-8''%C3%87i%C3%A7ek.png" })
                : response(req, res, 403, 'text/plain', 'invalid signature');
        }
        if (path === '/unknown' || path === '/wrong-type') {
            return file(req, res, path === '/unknown' ? 'application/octet-stream' : 'text/plain', smallPng);
        }
        if (path === '/unknown-length.png') {
            res.writeHead(200, { 'Content-Type': 'image/png' });
            if (req.method !== 'HEAD') {
                res.write(smallPng.subarray(0, 37));
                return res.end(smallPng.subarray(37));
            }
            return res.end();
        }
        if (path === '/odd-name.png') {
            return file(req, res, 'image/png', smallPng,
                { 'Content-Disposition': "attachment; filename*=UTF-8''..%2F..%5C%3Ctest%3E.exe" });
        }
        if (path === '/broken.png') {
            return file(req, res, 'image/png', smallPng.subarray(0, smallPng.length - 12));
        }
        if (path === '/fake.png') {
            return response(req, res, 200, 'image/png', '<!doctype html><h1>Access denied</h1>');
        }
        if (path === '/rate') {
            return response(req, res, 429, 'text/plain', 'rate limited', { 'Retry-After': '9' });
        }
        if (path === '/forbidden') {
            return response(req, res, 403, 'text/plain', 'forbidden');
        }
        if (path === '/too-large.png') {
            res.writeHead(200, { 'Content-Type': 'image/png', 'Content-Length': '1125899906842624' });
            return res.end();
        }
        if (path === '/timeout') {
            await sleep(3000);
            return response(req, res, 200, 'image/png', smallPng);
        }
        if (path === '/redirect' || path === '/redirect-loop' || path === '/redirect-local') {
            const location = path === '/redirect' ? '/direct.png' : path === '/redirect-loop'
                ? '/redirect-loop' : 'http://127.0.0.1:1/direct.png';
            return response(req, res, 302, 'text/plain', '', { Location: location });
        }
        if (path === '/resume.bmp' || path === '/truncated.bmp') {
            const etag = '"dropcord-fixture-v1"';
            const headers = path === '/resume.bmp' ? { ETag: etag } : {};
            if (req.method === 'HEAD') {
                return file(req, res, 'image/bmp', mediumBmp, headers);
            }
            if (req.headers.range && req.headers['if-range'] === etag) {
                ++stats.resumed;
                return file(req, res, 'image/bmp', mediumBmp, headers);
            }
            res.writeHead(200, { 'Content-Type': 'image/bmp', 'Content-Length': mediumBmp.length, ...headers });
            res.write(mediumBmp.subarray(0, 131072));
            await sleep(50);
            return res.destroy();
        }
        if (path.startsWith('/concurrent/') || path === '/slow.bmp') {
            if (req.method === 'HEAD') {
                return file(req, res, 'image/bmp', mediumBmp);
            }
            ++stats.concurrent;
            stats.peakConcurrent = Math.max(stats.peakConcurrent, stats.concurrent);
            res.writeHead(200, { 'Content-Type': 'image/bmp', 'Content-Length': mediumBmp.length });
            res.write(mediumBmp.subarray(0, 65536));
            await sleep(path === '/slow.bmp' ? 4000 : 300);
            --stats.concurrent;
            return res.end(mediumBmp.subarray(65536));
        }
        if (path === '/medium.bmp' || path === '/large.bmp') {
            return file(req, res, 'image/bmp', path === '/medium.bmp' ? mediumBmp : largeBmp);
        }
        if (path === '/gallery') {
            return file(req, res, 'text/html; charset=UTF-8', Buffer.from(
                '<!doctype html><title>Fixture gallery</title>' + openLicense +
                '<meta property="og:image" content="/photo.png"><nav><img src="/logo.png"></nav>' +
                '<main><figure><picture><source srcset="/photo-large.png 128w">' +
                '<img width="64" height="48" src="/photo.png"></picture></figure>' +
                '<figure><img width="64" height="48" src="/other.png"></figure></main>'));
        }
        if (path === '/weblog/article') {
            return file(req, res, 'text/html', Buffer.from('<html><title>Obscure publishing system</title><main>' +
                '<script type="application/ld+json">{"bad":</script>' +
                '<aside><img src="/logo.png"></aside><a download href="../photo.png">Original image</a>'));
        }
        if (path === '/structured') {
            const metadata = JSON.stringify({
                '@context': 'https://schema.org',
                '@type': 'ImageObject',
                name: 'Original',
                contentUrl: '/direct.png',
                width: 64,
                height: 48,
                license: 'https://creativecommons.org/licenses/by/4.0/',
                creator: { name: 'Dropcord fixtures' },
            });
            return file(req, res, 'text/html',
                Buffer.from('<html><main><script type="application/ld+json">' + metadata + '</script>'));
        }
        if (path === '/play-only') {
            return file(req, res, 'text/html', Buffer.from('<!doctype html>' +
                '<meta property="og:video" content="/other.png"><main><img src="/photo.png"></main>'));
        }
        if (path === '/disabled') {
            return file(req, res, 'text/html', Buffer.from('<!doctype html>' + openLicense +
                '<meta property="og:video" content="/direct.png"><video controlslist="nodownload" ' +
                'src="/direct.png"><source src="/photo.png"></video>'));
        }
        if (path === '/large-page') {
            return file(req, res, 'text/html', Buffer.alloc(3 * 1024 * 1024, 32));
        }
        if (path === '/protected.m3u8') {
            return file(req, res, 'application/vnd.apple.mpegurl', Buffer.from('#EXTM3U\n' +
                '#EXT-X-KEY:METHOD=AES-128,URI="/key"\n#EXTINF:1,\n/blocked.ts\n#EXT-X-ENDLIST\n'));
        }
        if (path === '/protected.mpd') {
            return file(req, res, 'application/dash+xml', Buffer.from(
                '<MPD type="static"><Period><AdaptationSet><ContentProtection schemeIdUri="urn:opaque"/>' +
                '<Representation><BaseURL>/blocked.ts</BaseURL></Representation></AdaptationSet></Period></MPD>'));
        }
        if (path === '/api/v1/videos/123456789abcdefghijklm' ||
            path === '/api/v1/videos/babbccdd-1460-4e40-97ef-5052328f4aa4') {
            const enabled = path.endsWith('123456789abcdefghijklm');
            const record = {
                uuid: enabled ? 'aabbccdd-1460-4e40-97ef-5052328f4aa4' : 'babbccdd-1460-4e40-97ef-5052328f4aa4',
                shortUUID: enabled ? '123456789abcdefghijklm' : 'z23456789abcdefghijklm',
                downloadEnabled: enabled,
                name: 'Synthetic silent patterns',
                duration: 3,
                privacy: { id: 1 },
                licence: { label: 'Public domain fixture' },
                files: [{ fileDownloadUrl: enabled ? '/stream/silent.mp4' : '/blocked.ts',
                    width: 160, height: 90, fps: 24 }],
            };
            return response(req, res, 200, 'application/json', JSON.stringify(record));
        }
        if (path === '/key' || path === '/blocked.ts') {
            ++stats.deniedKey;
            return response(req, res, 403, 'text/plain', 'not available');
        }
        if (path.startsWith('/stream/') && process.env.DROPCORD_FIXTURE_MEDIA) {
            const leaf = path.replace('/stream/', '');
            if (/^[A-Za-z0-9._-]+$/.test(leaf) && leaf !== '.' && leaf !== '..') {
                const bytes = await readFile(process.env.DROPCORD_FIXTURE_MEDIA + '/' + leaf);
                const type = leaf.endsWith('.m3u8') ? 'application/vnd.apple.mpegurl'
                    : leaf.endsWith('.mpd') ? 'application/dash+xml'
                    : leaf.endsWith('.wav') ? 'audio/wav'
                    : leaf.endsWith('.ts') ? 'video/mp2t' : 'video/mp4';
                return file(req, res, type, bytes);
            }
        }
        return response(req, res, 404, 'text/plain', 'not found');
    } catch {
        if (!res.headersSent) {
            response(req, res, 500, 'text/plain', 'fixture failure');
        } else {
            res.destroy();
        }
    }
});

fixture.listen(0, '127.0.0.1', () => console.log(fixture.address().port));
