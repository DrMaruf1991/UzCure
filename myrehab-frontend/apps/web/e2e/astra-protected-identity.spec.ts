import { test, expect } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import ts from 'typescript';
import type { ComponentProps } from 'react';

type Handle = { source: string; segment?: { startSeconds: number; endSeconds: number } };
type HarnessState = {
  handles: Array<{ path: string; signal: AbortSignal; resolve: (handle: Handle) => void }>;
  renderVideo: (identity: string) => void;
};
declare global { interface Window { __astraProtectedViewer: HarnessState } }

// Actual ReactDOM reconciliation of the real component, in Chrome. Only the
// network handle owner and presentation-only dependencies are substituted.
const packageFile = (name: string, file: string) => readFileSync(join(dirname(require.resolve(`${name}/package.json`)), 'cjs', file), 'utf8');
const modules: Record<string, string> = {
  react: packageFile('react', 'react.production.js'),
  'react/jsx-runtime': packageFile('react', 'react-jsx-runtime.production.js'),
  'react-dom': packageFile('react-dom', 'react-dom.production.js'),
  'react-dom/client': packageFile('react-dom', 'react-dom-client.production.js'),
  scheduler: packageFile('scheduler', 'scheduler.production.js'),
  component: ts.transpileModule(readFileSync(resolve('src/components/uz/protected-video.tsx'), 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 } }).outputText,
};
test('protected viewer retires playback and pending requests when content identity changes', async ({ page }) => {
  await page.route('https://synthetic.invalid/**', route => route.fulfill({ contentType: 'video/webm', body: readFileSync(resolve('e2e/fixtures/media/demonstration-160x120.webm')) }));
  await page.setContent('<div id="root"></div>');
  await page.evaluate(({ modules }) => {
    const cache: Record<string, { exports: unknown }> = {};
    const w: HarnessState = { handles: [], renderVideo: () => undefined };
    window.__astraProtectedViewer = w;
    const overrides: Record<string, unknown> = {
      'lucide-react': { PlayCircle: () => null },
      './primitives': { Button: (props: ComponentProps<'button'>) => (requireModule('react') as typeof import('react')).createElement('button', props) },
      '@/lib/i18n': { useLanguage: () => ({ lang: 'en' }) },
      '@/lib/exercise-video-viewer-copy': { EXERCISE_VIDEO_VIEWER_COPY: { en: { retry: 'Retry', loading: 'Loading', playbackFailed: 'Failed' } } },
      '@/lib/exercise-video-viewer': { videoCanSeekTo: () => true },
      '@/lib/media-playback': { playbackHandle: (path: string, signal: AbortSignal) => new Promise<Handle>(resolve => w.handles.push({ path, signal, resolve })) },
    };
    function requireModule(name: string): unknown {
      if (overrides[name]) return overrides[name];
      if (cache[name]) return cache[name].exports;
      const moduleRecord = { exports: {} }; cache[name] = moduleRecord;
      new Function('require', 'module', 'exports', 'process', modules[name])(requireModule, moduleRecord, moduleRecord.exports, { env: { NODE_ENV: 'production' } });
      return moduleRecord.exports;
    }
    const React = requireModule('react') as typeof import('react');
    const root = (requireModule('react-dom/client') as typeof import('react-dom/client')).createRoot(document.getElementById('root')!);
    const Component = (requireModule('component') as typeof import('../src/components/uz/protected-video')).ProtectedVideo;
    w.renderVideo = (identity: string) => root.render(React.createElement(Component, { contentPath: `/plans/jobs/job/media/${identity}/content`, name: identity, action: 'Watch', className: '' }));
    w.renderVideo('one');
  }, { modules });
  await page.getByRole('button', { name: 'Watch: one' }).click();
  await page.evaluate(() => window.__astraProtectedViewer.handles[0].resolve({ source: 'https://synthetic.invalid/one.webm' }));
  await expect(page.locator('[data-protected-video-player]')).toHaveAttribute('aria-label', 'Watch: one');
  await page.evaluate(() => window.__astraProtectedViewer.renderVideo('two'));
  await expect(page.getByRole('button', { name: 'Watch: two' })).toBeVisible();
  await expect(page.locator('[data-protected-video-player]')).toHaveCount(0);
  await page.getByRole('button', { name: 'Watch: two' }).click();
  await page.evaluate(() => window.__astraProtectedViewer.renderVideo('three'));
  await expect(page.getByRole('button', { name: 'Watch: three' })).toBeVisible();
  expect(await page.evaluate(() => window.__astraProtectedViewer.handles[1].signal.aborted)).toBe(true);
  await page.evaluate(() => window.__astraProtectedViewer.handles[1].resolve({ source: 'https://synthetic.invalid/two.webm' }));
  await expect(page.locator('[data-protected-video-player]')).toHaveCount(0);
});
