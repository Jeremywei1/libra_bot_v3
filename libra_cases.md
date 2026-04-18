# Libra Cases

---

## Case 1

### 名称
案例一：Search LT 单指标组 × 单指标 × 单维度

### 知识点
能否完成基本操作

### Libra URL
`https://libra-sg.tiktok-row.net/libra/flight/71854025/report/main`

### 适用 playbook key
- group_key: `search_lt`
- metric_key: `search_30s_days_last_30_day`
- dimension_name: `region`
- dimension_value: `GB`

---

## Case 2

### 名称
案例二：电商 30d 指标 × 单指标 × 单维度

### 知识点
能力能否泛化至不同指标组

### Libra URL
`https://libra-sg.tiktok-row.net/libra/flight/71854025/report/main`

### 适用 playbook key
- group_key: `eintent_lt`
- metric_key: `eintent_outmall_ecom30s_searchdays_last_30_day`
- dimension_name: `region`
- dimension_value: `GB`

---

## Case 3

### 名称
案例三：Search Full Scene 单指标组 × 单指标 × 单维度

### 知识点
能否识别不同实验组名称

### Libra URL
`https://libra-sg.tiktok-row.net/libra/flight/71927900/report/main`

### 适用 playbook key
- group_key: `search_full_scene_gmv_dau`
- metric_key: `gmv_dau`
- dimension_name: `country_code`
- dimension_value: `GB`

---

## Case 4

### 名称
案例四：同一 Libra 链接连续抓取两个指标组

### 知识点
能否在同一链接下顺序完成两次 query-and-extract

### Libra URL
`https://libra-sg.tiktok-row.net/libra/flight/71854025/report/main`

### Subrun 1
- group_key: `search_lt`
- metric_key: `search_30s_days_last_30_day`
- dimension_name: `region`
- dimension_value: `GB`

### Subrun 2
- group_key: `eintent_lt`
- metric_key: `eintent_outmall_ecom30s_searchdays_last_30_day`
- dimension_name: `region`
- dimension_value: `GB`

---

## Case 5

### 名称
案例五：通过 Case 3 链接连续抓取 Case 1/2/3 指标

### 知识点
验证多指标组是否可在同一 flight 下复用

### Libra URL
`https://libra-sg.tiktok-row.net/libra/flight/71927900/report/main`

### Subrun 1
- group_key: `search_lt`
- metric_key: `search_30s_days_last_30_day`
- dimension_name: `region`
- dimension_value: `GB`

### Subrun 2
- group_key: `eintent_lt`
- metric_key: `eintent_outmall_ecom30s_searchdays_last_30_day`
- dimension_name: `region`
- dimension_value: `GB`

### Subrun 3
- group_key: `search_full_scene_gmv_dau`
- metric_key: `gmv_dau`
- dimension_name: `country_code`
- dimension_value: `GB`

---

## Case 6

### 名称
案例六：通过某个libra链接连续抓取体验相关全部指标

### 知识点
验证多指标是否可在同libra链接&同指标组下的复用；以及同指标组多指标的读取

### Libra URL
`https://libra-sg.tiktok-row.net/libra/flight/71927900/report/main`

### Subrun 1
- group_key: `[DS验证] TT Ecom Search - Outside Mall Core Trading Metrics by card type // 商城外分卡片类型核心交易指标`
- metric_key: `电商结果PV覆盖率 ecom coverage`,`商品卡首屏覆盖率`,`电商视频覆盖率 ecom video coverage`,`电商直播覆盖率 ecom live coverage`,`店铺卡覆盖率`
- dimension_name: `country_code`
- dimension_value: `GB`


---

## Case 7

### 名称
案例七：单指标组 × 3指标 × 多维度

### 知识点
验证同一指标组下三指标与三维度多值选择是否可在一次 query-and-extract 内完成，并正确提取重复实验组在不同维度组合下的结果行

### Libra URL
`https://libra-sg.tiktok-row.net/libra/flight/71769950/report/main`

### Subrun 1
- group_key: `[DS验证]【14D】Trading Metrics - Full Scene Multi-dimension Cuped-14D搜索交易指标-全场景多维cuped`
- metric_key: `Last 14-day GMV/DAU | GMV/DAU`,`Last 14-day Main Order/DAU | Main Order/DAU`,`Last 14-day PayDays/DAU | PayDays/DAU`
- dimension_name: `region_group`
- dimension_value: `GB`,`EU5`
- dimension_name: `RegionxEnterFrom`
- dimension_value: `GB_out_mall`,`GB_mall`,`EU5_out_mall`,`EU5_mall`
- dimension_name: `RegionxChannel`
- dimension_value: `GB_综搜`,`GB_商品垂搜`,`EU5_综搜`,`EU5_商品垂搜`

---
