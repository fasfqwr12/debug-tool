# Scope HUD Reference Materials

本目录保存枪瞄 UI、操作流程、能量阈值、弹道算法校准用到的离线参考资料。

## Burris Eliminator 6 官方资料

目录：`docs/scope_reference/burris_eliminator6/`

- `burris_eliminator6_product_page.html`
  - 来源：https://www.burrisoptics.com/riflescopes/eliminator-6-4-20x52mm
  - 用途：HUD 分区、SCI 能量/速度提示、177 aiming points、Burris Connect/DOPE card 等产品说明对照。
- `Eliminator6_UserManual_Rev4-2_en.pdf`
  - 来源：https://www.burrisoptics.com/sites/default/files/content/files/2024-06/Eliminator6_UserManual_Rev4-2.pdf
  - 用途：英文主说明书，优先以它为准。
- `Eliminator6_UserManual_de_de.pdf`
- `Eliminator6_UserManual_es_es.pdf`
- `Eliminator6_UserManual_fr_fr.pdf`
- `Eliminator6_UserManual_it_it.pdf`
- `Eliminator6_UserManual_fi.pdf`
  - 来源：Burris 官方产品页 User Guides 表格中的各语言版本。
  - 用途：辅助核对界面词汇和流程说明。

## 开源弹道算法参考

目录：`docs/scope_reference/py_ballisticcalc/`

- 项目主页：https://github.com/o-murphy/py-ballisticcalc
- 文档入口：https://o-murphy.github.io/py-ballisticcalc
- 许可证：LGPL-3.0

已保存文件：

- `README.md`
- `LICENSE`
- `drag_tables.py`
- `drag_model.py`
- `shot.py`

用途：

- 作为本项目 C 弹道核心的回归参考，不直接把 LGPL 代码并入产品核心。
- G1/G7 标准阻力表、look angle 语义、zero elevation/barrel elevation 关系，均从该项目对照验证。
- 回归脚本：`tools/scope_ballistic_regression.py`
- 回归输出：`logs/scope_ballistic_regression.csv`、`logs/scope_ballistic_regression.json`

