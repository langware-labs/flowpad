import { ComputeNode } from '@sdk';
import { expect, it } from 'vitest';
import { FlowData } from '@sdk/flow_processing/flow-data';
import { FlowElementTypes } from '@sdk/flow_processing/flow-element-types';

it('a progress tick reaches its listeners and is not kept', () => {
  const node = new ComputeNode({ id: '00000000-0000-4000-8000-0000000000cc' });
  const heard: string[] = [];
  node.on('flow_data', (data: FlowData) => heard.push(data.elementType));
  node.handleFlowData(new FlowData(FlowElementTypes.PROGRESS_REPORT, '', { job_name: 'index' }));
  node.handleFlowData(new FlowData(FlowElementTypes.TEXT, 'Hello', {}));

  expect(heard).toEqual([FlowElementTypes.PROGRESS_REPORT, FlowElementTypes.TEXT]);
  expect(node.flowDataStream.items.map((item) => item.elementType)).toEqual([FlowElementTypes.TEXT]);
});
