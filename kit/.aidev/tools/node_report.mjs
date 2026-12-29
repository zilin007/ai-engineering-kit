// Run explicit node:test files. Test IDs are relative to the project root.
import { run } from 'node:test';
import { resolve, relative, sep } from 'node:path';
import { writeFileSync } from 'node:fs';

const target = process.env.AIDEV_REPORT;
delete process.env.AIDEV_REPORT;
const files = process.argv.slice(2).map(file => resolve(file));
if (!target || !files.length || new Set(files).size !== files.length) {
  console.error('请设置 AIDEV_REPORT，并逐个传入不重复的 node:test 文件路径');
  process.exit(2);
}

const report = { passed: [], failed: [], skipped: [] };
const byCase = {};
const errors = [];
const seen = new Set();
const names = [];
let invalid = false;

// The runner emits start and completion events in declaration order.
// Ignore successful file wrappers (including empty files) and suite totals.
for await (const { type, data } of run({ files })) {
  if (type === 'test:start') {
    names[data.nesting] = data.name;
    continue;
  }
  if (type === 'test:summary' && !data.success) invalid = true;
  if (type === 'test:stderr') process.stderr.write(data.message);
  if (type !== 'test:pass' && type !== 'test:fail') continue;
  const file = resolve(data.entryFile ?? data.file);
  const path = relative(process.cwd(), file).split(sep).join('/');
  const wrapper = data.nesting === 0 && file === resolve(data.name);
  const skipped = data.skip !== undefined || data.todo !== undefined;
  if (type === 'test:fail' && !skipped) {
    console.error(path, data.name, data.details.error);
    invalid = true;
  }
  if (wrapper && type === 'test:pass') {
    console.error('文件没有注册 node:test 用例', path);
    process.exitCode = 2;
    continue;
  }
  if (data.details.type === 'suite' &&
      (type === 'test:pass' || data.details.error?.failureType === 'subtestsFailed')) continue;
  const id = wrapper ? path : [path, ...names.slice(0, data.nesting), data.name].join('::');
  if (seen.has(id)) {
    console.error('重复的用例 ID', id);
    process.exitCode = 2;
    continue;
  }
  seen.add(id);
  const status = skipped ? 'skipped' : type === 'test:pass' ? 'passed' : 'failed';
  byCase[id] = path;
  if (status === 'failed' && (wrapper ||
      ![data.details.error?.cause?.code, data.details.error?.code].includes('ERR_ASSERTION'))) {
    errors.push(id);
  }
  report[status].push(id);
  console.log(status, id);
}

for (const results of Object.values(report)) results.sort();
writeFileSync(target, JSON.stringify({...report,files:byCase,errors}) + '\n', 'utf8');
if (!report.passed.length && !report.failed.length) console.error('没有实际执行的用例');
if (process.exitCode !== 2) process.exitCode = invalid || !report.passed.length || report.failed.length ? 1 : 0;
