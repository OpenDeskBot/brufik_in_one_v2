#pragma once

#include <Arduino.h>
#include "pb_model.h"
#include "local_idle_policy.h"

void pb_runtime_set_idle(IdleMode mode, bool absent);
void pb_runtime_clear_presence();

/**
 * pb v2 下行：解析帧队列 → 直接分发到 speaker/display/head → ack 泵。
 * WS 生命周期 / 收发在 ws_transport；本模块只处理 pb 业务。
 * 无本地环形缓冲；流控由服务端按 ack 节奏驱动。
 */

/** 初始化 pb_runtime（须在 setup_ws_transport 之前）。 */
bool setup_pb_runtime(void);

/** 启动 pb 泵任务（消费下行帧队列 + 分发）；须在 setup_pb_runtime 之后。 */
bool task_setup_pb_runtime(void);

/** Borrow the complete WS/USB frame for this call; queued payloads own their media. */
bool pb_runtime_enqueue_frame(const uint8_t* data, size_t length);

/** 清空待处理下行帧（new_session 等场景）。 */
void pb_runtime_discard_rx_queue(void);

/**
 * 中止当前 PB 会话。可由 ws_transport 等其它任务调用；实际执行器清理统一由
 * pb_runtime 任务完成，并可打断 executor-space / end 等待。
 */
void pb_runtime_abort_session(void);
