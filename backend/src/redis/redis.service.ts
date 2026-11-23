import { Injectable, OnModuleDestroy } from '@nestjs/common';
import { createClient } from 'redis';

@Injectable()
export class RedisService implements OnModuleDestroy {
  private client;

  constructor() {
    const host = process.env.REDIS_HOST ?? 'localhost';
    const port = process.env.REDIS_PORT ?? '6379';
    this.client = createClient({
      url: `redis://${host}:${port}`,
    });

    this.client.connect();
    this.client.on('connect', () => console.log('✅ Redis connected'));
    this.client.on('error', (err) => console.error('❌ Redis error:', err));
  }

  async onModuleDestroy() {
    await this.client.quit();
  }

  async set(key: string, value: any, ttl?: number) {
    const serialized = JSON.stringify(value);
    if (ttl) {
      await this.client.setEx(key, ttl, serialized);
    } else {
      await this.client.set(key, serialized);
    }
  }

  async get<T = any>(key: string): Promise<T | null> {
  const data = await this.client.get(key);
  return data ? JSON.parse(data) : null;
}

  async del(key: string) {
    await this.client.del(key);
  }

  async exists(key: string) {
    return await this.client.exists(key) === 1;
  }

  async flushAll() {
    await this.client.flushAll();
  }
}
