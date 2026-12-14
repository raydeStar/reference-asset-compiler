// The reviewed bake used this exact MikkTSpace implementation. Keep the glTF sign check in flow.py.
import { readFileSync, writeFileSync } from 'node:fs';
import { generateTangents } from './node_modules/three/examples/jsm/libs/mikktspace.module.js';

const input = process.argv[2];
const bytes = readFileSync(input);
const data = new Float32Array(bytes.buffer, bytes.byteOffset, bytes.length / 4);
const corners = data.length / 8;
const tangents = generateTangents(
  data.subarray(0, corners * 3),
  data.subarray(corners * 3, corners * 6),
  data.subarray(corners * 6)
);
writeFileSync(input + '.tan', tangents);
