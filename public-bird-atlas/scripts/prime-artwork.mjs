import {readFile, writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';

const target = new URL('../dist/server/index.js', import.meta.url);
const bytes = await readFile(new URL('../worker/artwork/booper-woodland.png', import.meta.url));
const sha256 = createHash('sha256').update(bytes).digest('hex');
const key = '/assets/booper-woodland.png?v=' + sha256.slice(0, 16);
const source = await readFile(target, 'utf8');
const marker = '/* BIRD_ATLAS_ARTWORK */ {}';
if (source.split(marker).length !== 2) throw Error('Expected one artwork cache marker');
const artwork = {[key]:{sha256, data:bytes.toString('base64')}};
await writeFile(target, source.replace(marker, JSON.stringify(artwork)));
console.log('Primed background cache: ' + bytes.length + ' bytes, version ' + sha256.slice(0, 16));
