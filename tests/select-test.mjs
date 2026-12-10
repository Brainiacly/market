// /tests/select-test.mjs
import nodeTest from 'node:test';
const disabled = new Set((process.env.MM_DISABLED_JS_TESTS || '').split(';').map(x => x.trim()).filter(Boolean));
export default function test(name, fn) {
    return nodeTest(name, disabled.has(name) ? {skip: 'disabled by MM_DISABLED_JS_TESTS'} : {}, fn);
}
