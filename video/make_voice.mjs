#!/usr/bin/env node
// 通过 CapCut MCP（剪映官方海外版，capcut_tts_submit / capcut_tts_query）生成 video/voice/s1..8.mp3。
// 同一音色「亲切女声」生成全部 8 句。需要：
//   - 一个已登录 CapCut MCP 的本地客户端（这里用 ducx app-server 的 MCP 通道，可换成别的 MCP 客户端）
//   - 环境变量 DUCX_BIN（默认 ducx）、CAPCUT_MCP_URL（默认 https://www.capcut.com/api/external_mcp）
// 用法:
//   node video/make_voice.mjs
// 说明：生成后的 mp3 用 ffmpeg 做响度归一（-16 LUFS）并转成 44.1k 单声道 wav，见 README。
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {randomUUID} from 'node:crypto';
import {existsSync, mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {setTimeout as wait} from 'node:timers/promises';
import {fileURLToPath} from 'node:url';
import {dirname, join} from 'node:path';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const outDir = join(ROOT, 'video', 'voice');
mkdirSync(outDir, {recursive: true});

const linesFile = join(outDir, 'lines.txt');
const lines = readFileSync(linesFile, 'utf8').trim().split('\n').map(l => l.split('|')[1]);

const url = process.env.CAPCUT_MCP_URL || 'https://www.capcut.com/api/external_mcp';
const ducx = process.env.DUCX_BIN || 'ducx';
const tools = ['capcut_tts_submit', 'capcut_tts_query', 'search_capcut_material'];
const client = spawn(ducx, ['-c', `mcp_servers.capcut.url=${JSON.stringify(url)}`,
  '-c', `mcp_servers.capcut.enabled_tools=${JSON.stringify(tools)}`, 'app-server', '--stdio'],
  {stdio: ['pipe', 'pipe', 'ignore']});
const rl = createInterface({input: client.stdout});
let seq = 0;
const clean = s => String(s).replace(/https?:[^\s"]+/g, '[url]').slice(0, 300);

function rpc(method, params) {
  return new Promise((resolve, reject) => {
    const id = ++seq;
    const t = setTimeout(() => reject(Error('Timeout ' + method)), 40000);
    function onLine(line) {
      let msg; try { msg = JSON.parse(line); } catch { return; }
      if (msg.method || msg.id !== id) return;
      clearTimeout(t); rl.off('line', onLine);
      if (msg.error) reject(Error(clean(msg.error.message))); else resolve(msg.result);
    }
    rl.on('line', onLine);
    client.stdin.write(JSON.stringify({jsonrpc: '2.0', id, method, params}) + '\n');
  });
}

try {
  await rpc('initialize', {clientInfo: {name: 'photo_dedupe_tts', version: '1.0'}, capabilities: {experimentalApi: true}});
  client.stdin.write(JSON.stringify({jsonrpc: '2.0', method: 'initialized'}) + '\n');
  const {thread} = await rpc('thread/start', {ephemeral: true, cwd: ROOT});
  const {data} = await rpc('mcpServerStatus/list', {threadId: thread.id, serverName: 'capcut', detail: 'toolsAndAuthOnly'});
  const cap = data.find(x => x.name === 'capcut');
  if (cap?.authStatus !== 'oAuth' || !tools.every(k => cap.tools[k])) throw Error('CapCut MCP 未授权或缺少工具');

  async function call(tool, args) {
    const r = await rpc('mcpServer/tool/call', {threadId: thread.id, server: 'capcut', tool, arguments: {...args, OSName: 'mac', platform: 'desktop'}});
    const text = r.content.filter(c => c.type === 'text').map(c => c.text).join(' ');
    if (r.isError) throw Error(clean(text));
    if (r.structuredContent) return r.structuredContent;
    try { return JSON.parse(text); } catch { throw Error(clean(text)); }
  }

  const catalog = await call('search_capcut_material', {type: 'tts_speaker_id', voice_language: 'zh-CN',
    prompt: '普通话亲切女声 自然女声 温柔知性 解说 vlog 生活口播', top_n: 20});
  const voice = catalog.items.find(v => v.title === '亲切女声' && v.speaker_id === 'BV007_streaming');
  if (!voice) throw Error('找不到亲切女声');
  console.log('voice:', voice.title, voice.speaker_id, voice.resource_id);

  for (let i = 0; i < lines.length; i++) {
    const n = i + 1;
    const stateFile = `${outDir}/s${n}.json`;
    const audioFile = `${outDir}/s${n}.mp3`;
    if (existsSync(audioFile)) { console.log(`s${n}: 已有音频，跳过`); continue; }
    let result;
    if (existsSync(stateFile)) {
      result = await call('capcut_tts_query', JSON.parse(readFileSync(stateFile, 'utf8')));
    } else {
      result = await call('capcut_tts_submit', {unique_key: randomUUID(), text: lines[i], voice_resource_id: voice.resource_id, language: 'zh-CN'});
      if (result.task_id) writeFileSync(stateFile, JSON.stringify({task_id: result.task_id}));
    }
    let ok = false;
    for (let k = 0; k <= 20; k++) {
      const {status, next_action, error_code, audio, task_id} = result;
      if (/pay|billing|confirm|upgrade|purchase|insufficient|credit|recharge/i.test([status, next_action, error_code].join(' ')))
        throw Error('需确认/付费: ' + JSON.stringify({status, next_action, error_code}));
      if (audio?.[0]?.url) {
        const item = audio[0];
        const resp = await fetch(item.url, {signal: AbortSignal.timeout(30000)});
        if (!resp.ok) throw Error('audio HTTP ' + resp.status);
        writeFileSync(audioFile, Buffer.from(await resp.arrayBuffer()));
        console.log(`s${n}: ok ${item.format} ${item.duration_ms}ms | ${lines[i]}`);
        ok = true; break;
      }
      if (!task_id) throw Error(`s${n}: 无 task_id`);
      await wait(Math.max(1, result.poll_after_seconds || 2) * 1000);
      result = await call('capcut_tts_query', {task_id});
    }
    if (!ok) throw Error(`s${n}: 超时未拿到音频`);
    // 转 wav 并统一响度到 -16 LUFS，44.1k 单声道
    const {execFileSync} = await import('node:child_process');
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', audioFile,
      '-af', 'loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100', '-ac', '1', '-c:a', 'pcm_s16le', `${outDir}/s${n}.wav`]);
  }
  console.log('DONE');
} catch (e) {
  console.error('ERR:', e.message);
  process.exitCode = 1;
} finally {
  rl.close(); client.stdin.end(); setTimeout(() => client.kill(), 1500).unref();
}
