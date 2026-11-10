/**
 * Generic JSON file operations service.
 * Provides read/write operations for JSON files via ComputeNode.
 */

import type { ComputeNode } from '../entities/compute-node/compute-node';

/**
 * Service for reading and writing JSON files on a compute node.
 */
export class JsonFileService {
  constructor(private computeNode: ComputeNode) {}

  /**
   * Read a JSON file and return its parsed contents.
   * @param path - Absolute path to the JSON file
   * @returns Parsed JSON data
   */
  async readJson<T = unknown>(path: string): Promise<T> {
    return await this.computeNode.getJsonFile<T>(path);
  }

  /**
   * Write JSON data to a file.
   * @param path - Absolute path to the JSON file
   * @param data - JSON data to write
   */
  async writeJson(path: string, data: unknown): Promise<void> {
    await this.computeNode.saveJsonFile(path, data);
  }
}
