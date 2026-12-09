'use strict';

/* Tests for ./restart-brake.js. Run: `node electron/restart-brake.test.js`. */

const assert = require('assert');
const { createRestartBrake } = require('./restart-brake');

let passed = 0;
const eq = (a, b, m) => { assert.deepStrictEqual(a, b, m); passed++; };

let clock = 0;
const b = createRestartBrake({ limit: 3, windowMs: 100, now: () => clock });
eq([b.allow(), b.allow(), b.allow()], [true, true, true], 'the first restarts go ahead');
eq(b.allow(), false, 'the 4th within the window is braked');
eq(b.count(), 3, 'counts the window');
clock += 101;
eq(b.allow(), true, 'old restarts age out');
b.allow(); b.allow();
eq(b.allow(), false, 'braked again');
b.release();
eq(b.allow(), true, 'the person chose to restart: counting starts afresh');
console.log(`restart-brake: ${passed} passed`);
