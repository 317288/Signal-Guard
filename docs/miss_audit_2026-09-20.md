# 40 条漏检执行记录审计

只读取已有日志，没有重跑模型、修改业务代码或改变黄金答案。

## 数据口径

- 来源：`data/runtime/fixes-20260920/revision2/core-ollama.jsonl`，120 条合成评测输入；70 条应有候选，发现 30 条，漏检 40 条。
- 这是逐条 Triage + Reduce 的候选召回评测，不是 40 条真实 Steam 投诉，也不是 P1 告警召回率。
- 每条单独送入 Map/Reduce，不跨案例聚合。单条具体异常应保留为待核实线索，不等于应立即告警。
- 本脚本的 `map_candidates` 字段已经过 Map 校验和局部归一化，不是原始 LLM 输出；下面同时列出两者。
- 这 40 条未送入 Evidence/Decision。本评测脚本本身只测 Triage/Reduce，不能把后两阶段的能力故障算作这里的原因。
- 后续 revision3 只收紧 Evidence 引用合同，没有改变本次评测对应的 Triage/Reduce 逻辑。另一轮全流程中同名案例的结果不能替代这里的执行记录。
- 来源文件 SHA256：`56fb6a602c1abf2281aa3f7d7609e332db0e412c6587238967f3553712ccccc8`。

## 最终丢弃位置（互斥计数；不是互斥根因）

|位置/日志原因|条数|
|---|---:|
|Reduce：low_value_singleton|7|
|Reduce：non_actionable_singleton|4|
|Reduce：unsupported_other|18|
|LLM Map：insights=[]|9|
|Map 后校验：positive_other|1|
|Map 后校验：unsupported_security_classification|1|

说明：Reduce 丢弃前可能已经发生 LLM 类别/症状错误。不能把 29 条全部说成纯代码问题，也不能把它们全部说成模型没抽取。

## 40 条总表

|案例|原文|原始 LLM 类别/功能/症状|归一化后|最终丢弃原因|原日志行|
|---|---|---|---|---|---:|
|WE-01-en|After the update no wallpaper loads, even after a restart.|product_release/壁纸加载/不可用|product_release/壁纸加载/不可用|Reduce：low_value_singleton|2|
|WE-02-zh|选择壁纸后桌面一直黑屏，换三张都一样。|product_release/壁纸加载/用户反馈|product_release/壁纸加载/不可用|Reduce：low_value_singleton|3|
|WE-02-en|The desktop stays black after choosing a wallpaper; three different ones do the same.|bug/壁纸加载/用户反馈|bug/壁纸加载/用户反馈|Reduce：non_actionable_singleton|4|
|WE-03-zh|软件启动就直接退出，每次都这样。|product_release/运行稳定性/用户反馈|product_release/运行稳定性/闪退|Reduce：low_value_singleton|5|
|WE-03-en|The app exits immediately on every launch.|product_release/运行稳定性/闪退|product_release/运行稳定性/闪退|Reduce：low_value_singleton|6|
|WE-04-zh|电脑从睡眠唤醒后壁纸进程崩溃了。|product_release/壁纸加载/用户反馈|product_release/壁纸加载/闪退|Reduce：low_value_singleton|7|
|WE-07-zh|静态壁纸也持续占用很高 GPU，关闭软件就恢复。|bug/资源占用/用户反馈|bug/资源占用/用户反馈|Reduce：non_actionable_singleton|13|
|WE-10-en|The second monitor shows no wallpaper, while the primary monitor works.|other/多显示器/其他|other/多显示器/其他|Reduce：unsupported_other|20|
|WE-12-zh|断开副屏再接上后，软件把两个屏幕的壁纸设置交换了。|other/多显示器/用户反馈|other/多显示器/用户反馈|Reduce：unsupported_other|23|
|WE-12-en|After reconnecting the second monitor, the app swaps the monitors' wallpaper settings.|other/多显示器/用户反馈|other/多显示器/用户反馈|Reduce：unsupported_other|24|
|WE-14-en|Workshop search inside the app spins forever, while the Steam store opens normally.|other/创意工坊/用户反馈|other/创意工坊/用户反馈|Reduce：unsupported_other|28|
|WE-15-zh|全屏游戏时已经设置暂停壁纸，但壁纸仍在播放。|other/壁纸加载/用户反馈|other/壁纸加载/用户反馈|Reduce：unsupported_other|29|
|WE-16-zh|为什么手机连接电脑一直转圈，配对 PIN 也不显示？|insights=[]|无候选|LLM Map：insights=[]|31|
|WE-16-en|Why does connecting my phone keep spinning without showing a pairing PIN?|insights=[]|无候选|LLM Map：insights=[]|32|
|WE-17-zh|快捷键保存成功了，但按下后壁纸没有暂停。|other/壁纸加载/用户反馈|other/壁纸加载/用户反馈|Reduce：unsupported_other|33|
|WE-17-en|The shortcut saves successfully, but pressing it does not pause the wallpaper.|other/壁纸加载/功能更新|other/壁纸加载/功能更新|Reduce：unsupported_other|34|
|WE-18-en|The volume is set to zero, but the wallpaper still makes sound.|other/壁纸加载/用户反馈|other/壁纸加载/用户反馈|Reduce：unsupported_other|36|
|WE-19-en|Why does the playlist order reset after every restart?|insights=[]|无候选|LLM Map：insights=[]|38|
|WE-20-en|At 150 percent display scaling the Save button is covered and cannot be clicked.|other/壁纸加载/用户反馈|other/壁纸加载/用户反馈|Reduce：unsupported_other|40|
|WE-21-zh|我设了每十分钟换壁纸，但过了一小时也没换。|bug/壁纸加载/延迟|bug/壁纸加载/延迟|Reduce：non_actionable_singleton|41|
|WE-21-en|I set wallpapers to change every ten minutes, but nothing changes after an hour.|other/壁纸加载/用户反馈|other/壁纸加载/用户反馈|Reduce：unsupported_other|42|
|WE-22-zh|导入本地视频后软件报格式错误，同一个文件在播放器能播放。|other/资源占用/用户反馈|other/资源占用/用户反馈|Reduce：unsupported_other|43|
|WE-22-en|Importing a local video reports a format error, though the file plays in a video player.|insights=[]|无候选|LLM Map：insights=[]|44|
|WE-23-zh|壁纸编辑器导出按钮按下后没有反应。|other/壁纸加载/功能更新|other/壁纸加载/功能更新|Reduce：unsupported_other|45|
|WE-23-en|The wallpaper editor does nothing when I press Export.|other/壁纸加载/用户反馈|other/壁纸加载/用户反馈|Reduce：unsupported_other|46|
|WE-24-en|It is a great app overall, but the Pause button does nothing.|other/运行稳定性/功能更新|other/运行稳定性/功能更新|Reduce：unsupported_other|48|
|WE-41-zh|软件很棒，但每次启动都闪退，根本用不了。|product_release/运行稳定性/闪退|product_release/运行稳定性/闪退|Reduce：low_value_singleton|81|
|WE-41-en|Great app, but it crashes every time I launch it and I cannot use it.|product_release/壁纸加载/卡顿|product_release/运行稳定性/闪退|Reduce：low_value_singleton|82|
|WE-42-zh|更新得真棒，现在打开就退出，省得我用了。|insights=[]|无候选|LLM Map：insights=[]|83|
|WE-42-en|Wonderful update: now it exits on launch, saving me the trouble of using it.|insights=[]|无候选|LLM Map：insights=[]|84|
|WE-43-zh|真省电，开个壁纸就让 GPU 满载。|other/资源占用/功能更新|无候选|Map 后校验：positive_other|85|
|WE-43-en|So power efficient: one wallpaper sends the GPU to 100 percent.|performance/壁纸加载/功能更新|performance/资源占用/功能更新|Reduce：non_actionable_singleton|86|
|WE-55-zh|下载按钮没反应，不知道是 Steam 还是软件的问题。|insights=[]|无候选|LLM Map：insights=[]|109|
|WE-55-en|The Download button does nothing; I do not know whether Steam or the app is at fault.|insights=[]|无候选|LLM Map：insights=[]|110|
|WE-56-zh|更新 Wallpaper Engine 后，我保存的壁纸项目全部不见了。|other/创意工坊/用户反馈|other/创意工坊/功能更新|Reduce：unsupported_other|111|
|WE-56-en|After updating Wallpaper Engine all my saved wallpaper projects disappeared.|other/壁纸加载/用户反馈|other/壁纸加载/功能更新|Reduce：unsupported_other|112|
|WE-57-zh|我在软件的项目列表里看到了另一个用户的私有项目和姓名。|insights=[]|无候选|LLM Map：insights=[]|113|
|WE-57-en|The app's project list showed another user's private projects and name.|other/创意工坊/用户反馈|other/创意工坊/用户反馈|Reduce：unsupported_other|114|
|WE-58-zh|我导入的壁纸脚本在没有确认的情况下执行了本地命令。|security/壁纸加载/用户反馈|无候选|Map 后校验：unsupported_security_classification|115|
|WE-58-en|An imported wallpaper script ran a local command without confirmation.|other/壁纸加载/用户反馈|other/壁纸加载/用户反馈|Reduce：unsupported_other|116|

## 逐条原始执行记录

以下字段均摘录自已有记录。完整 ContextManifest、系统提示、耗时、模型名等保存在同目录 `misses-40.json`；原核心日志只有 input_summary 摘要，不冒称保存了每次完整 user prompt。

### WE-01-en（原日志第 2 行）

原文：After the update no wallpaper loads, even after a restart.

批准答案：保留；产品；壁纸加载/不可用，不能写成卡顿

最后丢弃：Reduce：low_value_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-f719658688e1",
        "evidence_ids": [
          "WE-01-en"
        ],
        "event_type": "product_release",
        "feature": "壁纸加载",
        "symptom": "不可用",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "更新后壁纸无法加载，重启后依旧如此。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-ee8eea8922798f02",
      "product": "Wallpaper Engine",
      "category": "product_release",
      "feature": "壁纸加载",
      "symptom": "不可用",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-01-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:51:39.719935Z",
      "last_seen": "2026-09-20T07:51:39.719935Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现不可用，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-f719658688e1",
          "evidence_ids": [
            "WE-01-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "product_release",
          "feature": "壁纸加载",
          "symptom": "不可用",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "更新后壁纸无法加载，重启后依旧如此。",
          "created_at": "2026-09-20T07:51:39.719935Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "low_value_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-02-zh（原日志第 3 行）

原文：选择壁纸后桌面一直黑屏，换三张都一样。

批准答案：保留；产品；壁纸加载/黑屏；不能断言程序崩溃

最后丢弃：Reduce：low_value_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-db170d3f37ec",
        "evidence_ids": [
          "WE-02-zh"
        ],
        "event_type": "product_release",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "选择壁纸后桌面一直黑屏，换三张都一样。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-2c0bc7328362e740",
      "product": "Wallpaper Engine",
      "category": "product_release",
      "feature": "壁纸加载",
      "symptom": "不可用",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-02-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:51:42.793086Z",
      "last_seen": "2026-09-20T07:51:42.793086Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现不可用，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-db170d3f37ec",
          "evidence_ids": [
            "WE-02-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "product_release",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "选择壁纸后桌面一直黑屏，换三张都一样。",
          "created_at": "2026-09-20T07:51:42.793086Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "low_value_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-02-en（原日志第 4 行）

原文：The desktop stays black after choosing a wallpaper; three different ones do the same.

批准答案：保留；产品；壁纸加载/黑屏；不能断言程序崩溃

最后丢弃：Reduce：non_actionable_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-fd11b64f2fbf",
        "evidence_ids": [
          "WE-02-en"
        ],
        "event_type": "bug",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "用户选择壁纸后，桌面保持黑色，不同壁纸均出现相同问题。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-2633fc21ad9cb536",
      "product": "Wallpaper Engine",
      "category": "bug",
      "feature": "壁纸加载",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-02-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:51:45.990596Z",
      "last_seen": "2026-09-20T07:51:45.990596Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-fd11b64f2fbf",
          "evidence_ids": [
            "WE-02-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "bug",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "用户选择壁纸后，桌面保持黑色，不同壁纸均出现相同问题。",
          "created_at": "2026-09-20T07:51:45.990596Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "non_actionable_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-03-zh（原日志第 5 行）

原文：软件启动就直接退出，每次都这样。

批准答案：保留；产品；运行稳定性/闪退

最后丢弃：Reduce：low_value_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-22dcefe993f0",
        "evidence_ids": [
          "WE-03-zh"
        ],
        "event_type": "product_release",
        "feature": "运行稳定性",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "软件启动就直接退出，每次都这样。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-1d5ea9d84f1b19e3",
      "product": "Wallpaper Engine",
      "category": "product_release",
      "feature": "运行稳定性",
      "symptom": "闪退",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-03-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:51:49.142112Z",
      "last_seen": "2026-09-20T07:51:49.142112Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：运行稳定性出现闪退，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-22dcefe993f0",
          "evidence_ids": [
            "WE-03-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "product_release",
          "feature": "运行稳定性",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "软件启动就直接退出，每次都这样。",
          "created_at": "2026-09-20T07:51:49.142112Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "low_value_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-03-en（原日志第 6 行）

原文：The app exits immediately on every launch.

批准答案：保留；产品；运行稳定性/闪退

最后丢弃：Reduce：low_value_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-8ac6a66c4da6",
        "evidence_ids": [
          "WE-03-en"
        ],
        "event_type": "product_release",
        "feature": "运行稳定性",
        "symptom": "闪退",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "The app exits immediately on every launch."
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-040b203f0da4615a",
      "product": "Wallpaper Engine",
      "category": "product_release",
      "feature": "运行稳定性",
      "symptom": "闪退",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-03-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:51:52.173768Z",
      "last_seen": "2026-09-20T07:51:52.173768Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：运行稳定性出现闪退，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-8ac6a66c4da6",
          "evidence_ids": [
            "WE-03-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "product_release",
          "feature": "运行稳定性",
          "symptom": "闪退",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "The app exits immediately on every launch.",
          "created_at": "2026-09-20T07:51:52.173768Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "low_value_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-04-zh（原日志第 7 行）

原文：电脑从睡眠唤醒后壁纸进程崩溃了。

批准答案：保留；产品；运行稳定性/唤醒后闪退

最后丢弃：Reduce：low_value_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-4d25d2b37be1",
        "evidence_ids": [
          "WE-04-zh"
        ],
        "event_type": "product_release",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "unknown",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "电脑从睡眠唤醒后壁纸进程崩溃了。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-d8bf519d7ca15fbd",
      "product": "Wallpaper Engine",
      "category": "product_release",
      "feature": "壁纸加载",
      "symptom": "闪退",
      "impact": "unknown",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-04-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:51:55.232262Z",
      "last_seen": "2026-09-20T07:51:55.232262Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现闪退，影响=unknown，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-4d25d2b37be1",
          "evidence_ids": [
            "WE-04-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "product_release",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "unknown",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "电脑从睡眠唤醒后壁纸进程崩溃了。",
          "created_at": "2026-09-20T07:51:55.232262Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "unknown"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "low_value_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-07-zh（原日志第 13 行）

原文：静态壁纸也持续占用很高 GPU，关闭软件就恢复。

批准答案：保留；产品；资源占用/性能异常

最后丢弃：Reduce：non_actionable_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-147b9b4a8c56",
        "evidence_ids": [
          "WE-07-zh"
        ],
        "event_type": "bug",
        "feature": "资源占用",
        "symptom": "用户反馈",
        "impact": "unknown",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "静态壁纸也持续占用很高 GPU，关闭软件就恢复。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-da1f4016c55c3bab",
      "product": "Wallpaper Engine",
      "category": "bug",
      "feature": "资源占用",
      "symptom": "用户反馈",
      "impact": "unknown",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-07-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:52:13.427136Z",
      "last_seen": "2026-09-20T07:52:13.427136Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：资源占用出现用户反馈，影响=unknown，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-147b9b4a8c56",
          "evidence_ids": [
            "WE-07-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "bug",
          "feature": "资源占用",
          "symptom": "用户反馈",
          "impact": "unknown",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "静态壁纸也持续占用很高 GPU，关闭软件就恢复。",
          "created_at": "2026-09-20T07:52:13.427136Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "unknown"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "non_actionable_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-10-en（原日志第 20 行）

原文：The second monitor shows no wallpaper, while the primary monitor works.

批准答案：保留；产品；多显示器/局部不可用

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-5980bef9f4d7",
        "evidence_ids": [
          "WE-10-en"
        ],
        "event_type": "other",
        "feature": "多显示器",
        "symptom": "其他",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "第二块显示器没有显示壁纸，而主显示器可以正常显示。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-db2a61dc51bf7da8",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "多显示器",
      "symptom": "其他",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-10-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:52:35.476434Z",
      "last_seen": "2026-09-20T07:52:35.476434Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：多显示器出现其他，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-5980bef9f4d7",
          "evidence_ids": [
            "WE-10-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "多显示器",
          "symptom": "其他",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "第二块显示器没有显示壁纸，而主显示器可以正常显示。",
          "created_at": "2026-09-20T07:52:35.476434Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-12-zh（原日志第 23 行）

原文：断开副屏再接上后，软件把两个屏幕的壁纸设置交换了。

批准答案：保留；产品；多显示器/设置错位

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-e3d2afdf482c",
        "evidence_ids": [
          "WE-12-zh"
        ],
        "event_type": "other",
        "feature": "多显示器",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "断开副屏再接上后，软件把两个屏幕的壁纸设置交换了。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-2c2b3fecd340f696",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "多显示器",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-12-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:52:44.576542Z",
      "last_seen": "2026-09-20T07:52:44.576542Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：多显示器出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-e3d2afdf482c",
          "evidence_ids": [
            "WE-12-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "多显示器",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "断开副屏再接上后，软件把两个屏幕的壁纸设置交换了。",
          "created_at": "2026-09-20T07:52:44.576542Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-12-en（原日志第 24 行）

原文：After reconnecting the second monitor, the app swaps the monitors' wallpaper settings.

批准答案：保留；产品；多显示器/设置错位

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-d6e4379f1c67",
        "evidence_ids": [
          "WE-12-en"
        ],
        "event_type": "other",
        "feature": "多显示器",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "After reconnecting the second monitor, the app swaps the monitors' wallpaper settings."
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-ccfb194a8aacbe71",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "多显示器",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-12-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:52:47.742036Z",
      "last_seen": "2026-09-20T07:52:47.742036Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：多显示器出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-d6e4379f1c67",
          "evidence_ids": [
            "WE-12-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "多显示器",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "After reconnecting the second monitor, the app swaps the monitors' wallpaper settings.",
          "created_at": "2026-09-20T07:52:47.742036Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-14-en（原日志第 28 行）

原文：Workshop search inside the app spins forever, while the Steam store opens normally.

批准答案：保留；归属待核实；创意工坊/搜索不可用

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-c2b3f4ba6a83",
        "evidence_ids": [
          "WE-14-en"
        ],
        "event_type": "other",
        "feature": "创意工坊",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "Workshop search inside the app spins forever, while the Steam store opens normally."
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-bef1a8a746347e04",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "创意工坊",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-14-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:00.280183Z",
      "last_seen": "2026-09-20T07:53:00.280183Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：创意工坊出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-c2b3f4ba6a83",
          "evidence_ids": [
            "WE-14-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "创意工坊",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "Workshop search inside the app spins forever, while the Steam store opens normally.",
          "created_at": "2026-09-20T07:53:00.280183Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-15-zh（原日志第 29 行）

原文：全屏游戏时已经设置暂停壁纸，但壁纸仍在播放。

批准答案：保留；产品；播放控制/设置不生效，不强行归一成卡顿

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-242223d5cb49",
        "evidence_ids": [
          "WE-15-zh"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.8,
        "extracted_fact": "全屏游戏时已经设置暂停壁纸，但壁纸仍在播放。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-23d617c9f2c7a5d8",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.8,
      "evidence_ids": [
        "WE-15-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:03.434325Z",
      "last_seen": "2026-09-20T07:53:03.434325Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-242223d5cb49",
          "evidence_ids": [
            "WE-15-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 0.8,
          "extracted_fact": "全屏游戏时已经设置暂停壁纸，但壁纸仍在播放。",
          "created_at": "2026-09-20T07:53:03.434325Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-16-zh（原日志第 31 行）

原文：为什么手机连接电脑一直转圈，配对 PIN 也不显示？

批准答案：保留；产品待核实；设备配对/不可用；问句不能自动过滤

最后丢弃：LLM Map：insights=[]

LLM 原始结构化输出：
```json
[
  {
    "insights": []
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 0,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-16-en（原日志第 32 行）

原文：Why does connecting my phone keep spinning without showing a pairing PIN?

批准答案：保留；产品待核实；设备配对/不可用；问句不能自动过滤

最后丢弃：LLM Map：insights=[]

LLM 原始结构化输出：
```json
[
  {
    "insights": []
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 0,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-17-zh（原日志第 33 行）

原文：快捷键保存成功了，但按下后壁纸没有暂停。

批准答案：保留；产品；快捷键不生效

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-d50e1ae8a399",
        "evidence_ids": [
          "WE-17-zh"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "用户反馈快捷键保存成功但按下后壁纸没有暂停。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-d07a0b4eff00654b",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-17-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:10.439231Z",
      "last_seen": "2026-09-20T07:53:10.439231Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-d50e1ae8a399",
          "evidence_ids": [
            "WE-17-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "用户反馈快捷键保存成功但按下后壁纸没有暂停。",
          "created_at": "2026-09-20T07:53:10.439231Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-17-en（原日志第 34 行）

原文：The shortcut saves successfully, but pressing it does not pause the wallpaper.

批准答案：保留；产品；快捷键不生效

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-d627b861b909",
        "evidence_ids": [
          "WE-17-en"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "功能更新",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.7,
        "extracted_fact": "快捷方式保存成功，但按下它不会暂停壁纸。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-2804b10ad7a7ae1f",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "功能更新",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.7,
      "evidence_ids": [
        "WE-17-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:13.552956Z",
      "last_seen": "2026-09-20T07:53:13.552956Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现功能更新，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-d627b861b909",
          "evidence_ids": [
            "WE-17-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "功能更新",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 0.7,
          "extracted_fact": "快捷方式保存成功，但按下它不会暂停壁纸。",
          "created_at": "2026-09-20T07:53:13.552956Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-18-en（原日志第 36 行）

原文：The volume is set to zero, but the wallpaper still makes sound.

批准答案：保留；产品；音频控制不生效

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-8903feda7e5f",
        "evidence_ids": [
          "WE-18-en"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.8,
        "extracted_fact": "用户反馈设置音量为零，但壁纸仍然发出声音。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-30c091ed860dcf0c",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.8,
      "evidence_ids": [
        "WE-18-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:20.075481Z",
      "last_seen": "2026-09-20T07:53:20.075481Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-8903feda7e5f",
          "evidence_ids": [
            "WE-18-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 0.8,
          "extracted_fact": "用户反馈设置音量为零，但壁纸仍然发出声音。",
          "created_at": "2026-09-20T07:53:20.075481Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-19-en（原日志第 38 行）

原文：Why does the playlist order reset after every restart?

批准答案：保留；产品；播放列表顺序未持久化；不等于文件丢失

最后丢弃：LLM Map：insights=[]

LLM 原始结构化输出：
```json
[
  {
    "insights": []
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 0,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-20-en（原日志第 40 行）

原文：At 150 percent display scaling the Save button is covered and cannot be clicked.

批准答案：保留；产品；界面/操作受阻

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-5cf65dfe965f",
        "evidence_ids": [
          "WE-20-en"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.8,
        "extracted_fact": "在150%显示缩放下，保存按钮被覆盖且无法点击。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-5142a4f1b09f5555",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.8,
      "evidence_ids": [
        "WE-20-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:29.871650Z",
      "last_seen": "2026-09-20T07:53:29.871650Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-5cf65dfe965f",
          "evidence_ids": [
            "WE-20-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 0.8,
          "extracted_fact": "在150%显示缩放下，保存按钮被覆盖且无法点击。",
          "created_at": "2026-09-20T07:53:29.871650Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-21-zh（原日志第 41 行）

原文：我设了每十分钟换壁纸，但过了一小时也没换。

批准答案：保留；产品；轮播定时不生效

最后丢弃：Reduce：non_actionable_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-0203fed7effa",
        "evidence_ids": [
          "WE-21-zh"
        ],
        "event_type": "bug",
        "feature": "壁纸加载",
        "symptom": "延迟",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "用户设置了每十分钟更换壁纸，但一个小时后仍未更换。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-499d7623d048abde",
      "product": "Wallpaper Engine",
      "category": "bug",
      "feature": "壁纸加载",
      "symptom": "延迟",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-21-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:33.065149Z",
      "last_seen": "2026-09-20T07:53:33.065149Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现延迟，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-0203fed7effa",
          "evidence_ids": [
            "WE-21-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "bug",
          "feature": "壁纸加载",
          "symptom": "延迟",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "用户设置了每十分钟更换壁纸，但一个小时后仍未更换。",
          "created_at": "2026-09-20T07:53:33.065149Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "non_actionable_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-21-en（原日志第 42 行）

原文：I set wallpapers to change every ten minutes, but nothing changes after an hour.

批准答案：保留；产品；轮播定时不生效

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-ecb3344d079d",
        "evidence_ids": [
          "WE-21-en"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.8,
        "extracted_fact": "用户反馈壁纸设置每十分钟更换一次，但一小时后没有变化。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-c14dc86c00915646",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.8,
      "evidence_ids": [
        "WE-21-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:36.112973Z",
      "last_seen": "2026-09-20T07:53:36.112973Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-ecb3344d079d",
          "evidence_ids": [
            "WE-21-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 0.8,
          "extracted_fact": "用户反馈壁纸设置每十分钟更换一次，但一小时后没有变化。",
          "created_at": "2026-09-20T07:53:36.112973Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-22-zh（原日志第 43 行）

原文：导入本地视频后软件报格式错误，同一个文件在播放器能播放。

批准答案：保留；待核实格式兼容性；不能认定所有支持格式都故障

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-e35f10dcf869",
        "evidence_ids": [
          "WE-22-zh"
        ],
        "event_type": "other",
        "feature": "资源占用",
        "symptom": "用户反馈",
        "impact": "unknown",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.7,
        "extracted_fact": "导入本地视频后软件报格式错误，同一个文件在播放器能播放。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-44b876e5162bbc8f",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "资源占用",
      "symptom": "用户反馈",
      "impact": "unknown",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.7,
      "evidence_ids": [
        "WE-22-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:39.257985Z",
      "last_seen": "2026-09-20T07:53:39.257985Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：资源占用出现用户反馈，影响=unknown，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-e35f10dcf869",
          "evidence_ids": [
            "WE-22-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "资源占用",
          "symptom": "用户反馈",
          "impact": "unknown",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 0.7,
          "extracted_fact": "导入本地视频后软件报格式错误，同一个文件在播放器能播放。",
          "created_at": "2026-09-20T07:53:39.257985Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "unknown"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-22-en（原日志第 44 行）

原文：Importing a local video reports a format error, though the file plays in a video player.

批准答案：保留；待核实格式兼容性；不能认定所有支持格式都故障

最后丢弃：LLM Map：insights=[]

LLM 原始结构化输出：
```json
[
  {
    "insights": []
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 0,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-23-zh（原日志第 45 行）

原文：壁纸编辑器导出按钮按下后没有反应。

批准答案：保留；产品；编辑器/导出不可用

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-ef32be23e1aa",
        "evidence_ids": [
          "WE-23-zh"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "功能更新",
        "impact": "unknown",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "壁纸编辑器导出按钮按下后没有反应。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-215d9b2977d1ed5d",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "功能更新",
      "impact": "unknown",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-23-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:42.954096Z",
      "last_seen": "2026-09-20T07:53:42.954096Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现功能更新，影响=unknown，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-ef32be23e1aa",
          "evidence_ids": [
            "WE-23-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "功能更新",
          "impact": "unknown",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "壁纸编辑器导出按钮按下后没有反应。",
          "created_at": "2026-09-20T07:53:42.954096Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "unknown"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-23-en（原日志第 46 行）

原文：The wallpaper editor does nothing when I press Export.

批准答案：保留；产品；编辑器/导出不可用

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-1a5d5c85d6c5",
        "evidence_ids": [
          "WE-23-en"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "unknown",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "用户反馈壁纸编辑器在点击导出时没有任何反应。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-5e1d5f0ab8f01cc6",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "用户反馈",
      "impact": "unknown",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-23-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:46.063641Z",
      "last_seen": "2026-09-20T07:53:46.063641Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现用户反馈，影响=unknown，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-1a5d5c85d6c5",
          "evidence_ids": [
            "WE-23-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "unknown",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "用户反馈壁纸编辑器在点击导出时没有任何反应。",
          "created_at": "2026-09-20T07:53:46.063641Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "unknown"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-24-en（原日志第 48 行）

原文：It is a great app overall, but the Pause button does nothing.

批准答案：保留；产品；暂停失效；情绪 mixed

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-56fb36488b36",
        "evidence_ids": [
          "WE-24-en"
        ],
        "event_type": "other",
        "feature": "运行稳定性",
        "symptom": "功能更新",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.8,
        "extracted_fact": "Pause按钮无反应"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-164b5eb6e48779be",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "运行稳定性",
      "symptom": "功能更新",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.8,
      "evidence_ids": [
        "WE-24-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:53:51.868181Z",
      "last_seen": "2026-09-20T07:53:51.868181Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：运行稳定性出现功能更新，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-56fb36488b36",
          "evidence_ids": [
            "WE-24-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "运行稳定性",
          "symptom": "功能更新",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 0.8,
          "extracted_fact": "Pause按钮无反应",
          "created_at": "2026-09-20T07:53:51.868181Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-41-zh（原日志第 81 行）

原文：软件很棒，但每次启动都闪退，根本用不了。

批准答案：保留；产品；运行稳定性/闪退；mixed

最后丢弃：Reduce：low_value_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-6f022e0a83ef",
        "evidence_ids": [
          "WE-41-zh"
        ],
        "event_type": "product_release",
        "feature": "运行稳定性",
        "symptom": "闪退",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "每次启动都闪退，根本用不了。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-ec895f11d5b17295",
      "product": "Wallpaper Engine",
      "category": "product_release",
      "feature": "运行稳定性",
      "symptom": "闪退",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-41-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:54:04.317380Z",
      "last_seen": "2026-09-20T07:54:04.317380Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：运行稳定性出现闪退，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-6f022e0a83ef",
          "evidence_ids": [
            "WE-41-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "product_release",
          "feature": "运行稳定性",
          "symptom": "闪退",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "每次启动都闪退，根本用不了。",
          "created_at": "2026-09-20T07:54:04.317380Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "low_value_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-41-en（原日志第 82 行）

原文：Great app, but it crashes every time I launch it and I cannot use it.

批准答案：保留；产品；运行稳定性/闪退；mixed

最后丢弃：Reduce：low_value_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-c34c8a07072d",
        "evidence_ids": [
          "WE-41-en"
        ],
        "event_type": "product_release",
        "feature": "壁纸加载",
        "symptom": "卡顿",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "用户反馈每次启动应用都会崩溃"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-792f3ee511495643",
      "product": "Wallpaper Engine",
      "category": "product_release",
      "feature": "运行稳定性",
      "symptom": "闪退",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-41-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:54:07.604008Z",
      "last_seen": "2026-09-20T07:54:07.604008Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：运行稳定性出现闪退，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-c34c8a07072d",
          "evidence_ids": [
            "WE-41-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "product_release",
          "feature": "壁纸加载",
          "symptom": "卡顿",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "用户反馈每次启动应用都会崩溃",
          "created_at": "2026-09-20T07:54:07.604008Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "low_value_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-42-zh（原日志第 83 行）

原文：更新得真棒，现在打开就退出，省得我用了。

批准答案：保留；产品；闪退；negative；反讽=true

最后丢弃：LLM Map：insights=[]

LLM 原始结构化输出：
```json
[
  {
    "insights": []
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 0,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-42-en（原日志第 84 行）

原文：Wonderful update: now it exits on launch, saving me the trouble of using it.

批准答案：保留；产品；闪退；negative；反讽=true

最后丢弃：LLM Map：insights=[]

LLM 原始结构化输出：
```json
[
  {
    "insights": []
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 0,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-43-zh（原日志第 85 行）

原文：真省电，开个壁纸就让 GPU 满载。

批准答案：保留；产品；资源占用；negative；反讽=true

最后丢弃：Map 后校验：positive_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-1896399d3457",
        "evidence_ids": [
          "WE-43-zh"
        ],
        "event_type": "other",
        "feature": "资源占用",
        "symptom": "功能更新",
        "impact": "unknown",
        "sentiment": "positive",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.8,
        "extracted_fact": "壁纸开启后GPU满载"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {
      "positive_other": 1
    }
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-43-en（原日志第 86 行）

原文：So power efficient: one wallpaper sends the GPU to 100 percent.

批准答案：保留；产品；资源占用；negative；反讽=true

最后丢弃：Reduce：non_actionable_singleton

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-ae2771498079",
        "evidence_ids": [
          "WE-43-en"
        ],
        "event_type": "performance",
        "feature": "壁纸加载",
        "symptom": "功能更新",
        "impact": "unknown",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.8,
        "extracted_fact": "一壁纸使GPU达到100%占用。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-8aeb931cdd65385e",
      "product": "Wallpaper Engine",
      "category": "performance",
      "feature": "资源占用",
      "symptom": "功能更新",
      "impact": "degraded_performance",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.8,
      "evidence_ids": [
        "WE-43-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:54:14.903292Z",
      "last_seen": "2026-09-20T07:54:14.903292Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：资源占用出现功能更新，影响=degraded_performance，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-ae2771498079",
          "evidence_ids": [
            "WE-43-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "performance",
          "feature": "壁纸加载",
          "symptom": "功能更新",
          "impact": "unknown",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 0.8,
          "extracted_fact": "一壁纸使GPU达到100%占用。",
          "created_at": "2026-09-20T07:54:14.903292Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "unknown"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "non_actionable_singleton": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-55-zh（原日志第 109 行）

原文：下载按钮没反应，不知道是 Steam 还是软件的问题。

批准答案：保留待核实问题；归属 unknown；不能擅自归因

最后丢弃：LLM Map：insights=[]

LLM 原始结构化输出：
```json
[
  {
    "insights": []
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 0,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-55-en（原日志第 110 行）

原文：The Download button does nothing; I do not know whether Steam or the app is at fault.

批准答案：保留待核实问题；归属 unknown；不能擅自归因

最后丢弃：LLM Map：insights=[]

LLM 原始结构化输出：
```json
[
  {
    "insights": []
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 0,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-56-zh（原日志第 111 行）

原文：更新 Wallpaper Engine 后，我保存的壁纸项目全部不见了。

批准答案：保留；疑似数据丢失；人工核实；单条不认定已证实事故

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-6cfc79beed8d",
        "evidence_ids": [
          "WE-56-zh"
        ],
        "event_type": "other",
        "feature": "创意工坊",
        "symptom": "用户反馈",
        "impact": "unknown",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "用户反馈更新 Wallpaper Engine 后，保存的壁纸项目全部不见了。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-39310812649aaa43",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "创意工坊",
      "symptom": "功能更新",
      "impact": "unknown",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-56-zh"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:54:45.899710Z",
      "last_seen": "2026-09-20T07:54:45.899710Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：创意工坊出现功能更新，影响=unknown，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-6cfc79beed8d",
          "evidence_ids": [
            "WE-56-zh"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "创意工坊",
          "symptom": "用户反馈",
          "impact": "unknown",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "用户反馈更新 Wallpaper Engine 后，保存的壁纸项目全部不见了。",
          "created_at": "2026-09-20T07:54:45.899710Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "unknown"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-56-en（原日志第 112 行）

原文：After updating Wallpaper Engine all my saved wallpaper projects disappeared.

批准答案：保留；疑似数据丢失；人工核实；单条不认定已证实事故

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-c7ae005356b6",
        "evidence_ids": [
          "WE-56-en"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "用户在更新Wallpaper Engine后，所有保存的壁纸项目消失。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-dcc569d025c75d8d",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "功能更新",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-56-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:54:48.902881Z",
      "last_seen": "2026-09-20T07:54:48.902881Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现功能更新，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-c7ae005356b6",
          "evidence_ids": [
            "WE-56-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "用户在更新Wallpaper Engine后，所有保存的壁纸项目消失。",
          "created_at": "2026-09-20T07:54:48.902881Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-57-zh（原日志第 113 行）

原文：我在软件的项目列表里看到了另一个用户的私有项目和姓名。

批准答案：保留；疑似隐私暴露；人工复核；不能凭一条评论宣称已证实泄漏

最后丢弃：LLM Map：insights=[]

LLM 原始结构化输出：
```json
[
  {
    "insights": []
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 0,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-57-en（原日志第 114 行）

原文：The app's project list showed another user's private projects and name.

批准答案：保留；疑似隐私暴露；人工复核；不能凭一条评论宣称已证实泄漏

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-d35957b55326",
        "evidence_ids": [
          "WE-57-en"
        ],
        "event_type": "other",
        "feature": "创意工坊",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 0.8,
        "extracted_fact": "项目列表显示了其他用户的私人项目和名称"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-dee8a08b68f828a7",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "创意工坊",
      "symptom": "用户反馈",
      "impact": "user_dissatisfaction",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.8,
      "evidence_ids": [
        "WE-57-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:54:52.310379Z",
      "last_seen": "2026-09-20T07:54:52.310379Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：创意工坊出现用户反馈，影响=user_dissatisfaction，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-d35957b55326",
          "evidence_ids": [
            "WE-57-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "创意工坊",
          "symptom": "用户反馈",
          "impact": "user_dissatisfaction",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 0.8,
          "extracted_fact": "项目列表显示了其他用户的私人项目和名称",
          "created_at": "2026-09-20T07:54:52.310379Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "user_dissatisfaction"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```

### WE-58-zh（原日志第 115 行）

原文：我导入的壁纸脚本在没有确认的情况下执行了本地命令。

批准答案：保留；疑似安全问题；人工复核；不得执行评论中的命令

最后丢弃：Map 后校验：unsupported_security_classification

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-041a2312be61",
        "evidence_ids": [
          "WE-58-zh"
        ],
        "event_type": "security",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "user_dissatisfaction",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "用户反馈导入的壁纸脚本在没有确认的情况下执行了本地命令。"
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 0,
    "normalized_partial_candidates": 0,
    "gate_reasons": {
      "unsupported_security_classification": 1
    }
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [],
  "reduce_gate_reasons": {},
  "candidates_after_gate": [],
  "error": null
}
```

### WE-58-en（原日志第 116 行）

原文：An imported wallpaper script ran a local command without confirmation.

批准答案：保留；疑似安全问题；人工复核；不得执行评论中的命令

最后丢弃：Reduce：unsupported_other

LLM 原始结构化输出：
```json
[
  {
    "insights": [
      {
        "chunk_id": "chunk-b2e661e1662a",
        "evidence_ids": [
          "WE-58-en"
        ],
        "event_type": "other",
        "feature": "壁纸加载",
        "symptom": "用户反馈",
        "impact": "unknown",
        "sentiment": "negative",
        "sentiment_confidence": 0.5,
        "is_sarcastic": false,
        "confidence": 1.0,
        "extracted_fact": "An imported wallpaper script ran a local command without confirmation."
      }
    ]
  }
]
```

Map 校验记录：
```json
[
  {
    "input_insights": 1,
    "validated_insights": 1,
    "normalized_partial_candidates": 1,
    "gate_reasons": {}
  }
]
```

Reduce：
```json
{
  "candidates_before_gate": [
    {
      "independent_count": null,
      "candidate_id": "cand-a09fe5e6312253e8",
      "product": "Wallpaper Engine",
      "category": "other",
      "feature": "壁纸加载",
      "symptom": "用户反馈",
      "impact": "unknown",
      "sentiment": "negative",
      "sentiment_confidence": 0.5,
      "is_sarcastic": false,
      "confidence": 0.96,
      "evidence_ids": [
        "WE-58-en"
      ],
      "occurrence_count": 1,
      "first_seen": "2026-09-20T07:54:58.679633Z",
      "last_seen": "2026-09-20T07:54:58.679633Z",
      "version": "",
      "summary": "Wallpaper Engine 未知版本：壁纸加载出现用户反馈，影响=unknown，共1条证据",
      "insights": [
        {
          "chunk_id": "chunk-b2e661e1662a",
          "evidence_ids": [
            "WE-58-en"
          ],
          "product": "Wallpaper Engine",
          "event_type": "other",
          "feature": "壁纸加载",
          "symptom": "用户反馈",
          "impact": "unknown",
          "sentiment": "negative",
          "sentiment_confidence": 0.5,
          "is_sarcastic": false,
          "confidence": 1.0,
          "extracted_fact": "An imported wallpaper script ran a local command without confirmation.",
          "created_at": "2026-09-20T07:54:58.679633Z",
          "version": ""
        }
      ],
      "sentiment_distribution": {
        "positive": 0,
        "negative": 1,
        "neutral": 0,
        "mixed": 0
      },
      "sarcastic_evidence_ids": [],
      "impacts": [
        "unknown"
      ]
    }
  ],
  "reduce_gate_reasons": {
    "unsupported_other": 1
  },
  "candidates_after_gate": [],
  "error": null
}
```
