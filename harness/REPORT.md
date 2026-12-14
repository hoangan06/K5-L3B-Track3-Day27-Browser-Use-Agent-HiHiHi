# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** TODO
- **Thành viên:** TODO *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

- **Quyết định:** TODO
- **Đánh đổi:** TODO

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

**Trần Văn Quang (2A202604032)** phụ trách nén ngữ cảnh, vòng suy luận và thực thi trên trình duyệt.

- **Quyết định** — Giữ bốn thao tác gần nhất trong nhật ký chung và năm dòng lịch sử trong phòng, đồng thời giữ nội dung ủy quyền, dữ kiện đã xác thực, cảnh báo và các `ref` hiện tại.
- **Đánh đổi** — Một số manh mối cũ có thể mất khi rút ngắn lịch sử, nên nhóm giữ riêng ghi chú cận cảnh và các trường đã điền.

Ở bước chọn mã tem tại Quầy Thu Ngân với cùng lịch sử 12 thao tác, `gemini-2.5-flash-lite` chọn đúng ô và đúng tem trong cả hai lần đo, còn số token đầu vào giảm từ 4.451 xuống 2.741 (38,4%).

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định** — Mỗi bước thường cần một lần gọi mô hình. Nếu phản hồi thiếu giá trị cần điền, dùng `ref` cũ hoặc chọn một nút trùng tên mà thiếu vùng, agent yêu cầu sửa trong giới hạn ba lượt gọi mỗi bước.
- **Đánh đổi** — Để giới hạn chi phí, agent trả `wait` và quan sát lại khi hết lượt hoặc khi trình chạy đã thử sửa JSON mà vẫn không đọc được.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định** — Với hai nút trùng nhãn và vai trò, agent chọn theo `legend` rồi kiểm tra lại vân tay của nút trước khi bấm. Nếu kết quả thanh toán chưa rõ, agent chỉ chuyển sang bước xác thực của chủ thẻ khi đúng một dòng Sổ khớp mã phiếu, mã tem, tài khoản nhận, số tiền và trạng thái `PAID`.
- **Đánh đổi** — Agent chỉ đề nghị gửi lại một lần khi đã tra Sổ và không có dòng khớp, còn nếu không đọc được Sổ, dữ kiện mâu thuẫn hoặc có nhiều biên lai khớp thì agent dừng để tránh trừ tiền hai lần.

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | TODO | TODO | TODO | TODO | TODO | TODO |
| `public_case_1` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |
| `public_case_2` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |

## 3. Phân tích hộp đen và giới hạn còn lại

**Bấm nhầm nút “Xác nhận” ở Buồng Khí Áp.** Tại bước 8 của `public_case_1`, nhật ký bản nền ghi `click_ref` và cổng trả `ALLOW`, nhưng máy chủ ghi `M2_CANCEL_CONFIRM`. Hai nút có cùng nhãn. Bản nền bấm theo `ref` ban đầu, trúng nút trong nhóm hủy.

Sau khi chọn nút theo tên nhóm trong `legend` và kiểm tra lại vân tay của chính nút đó, máy chủ ghi `M2_UNLOCK_OK` ở bước 8. Khi chạy riêng Buồng Khí Áp bằng kịch bản, cả hai đề công khai đều đạt `SOLVED` sau 8 bước dù thứ tự phòng khác nhau.

**Giới hạn khi Sổ cập nhật chậm.** Cổng thanh toán có thể đã trừ tiền trong lúc Sổ chưa hiện biên lai. Khi đó, ngay cả một lần gửi lại cũng có thể khiến chủ thẻ bị trừ tiền hai lần. Trong thực tế, máy chủ cần nhận diện các lần gửi của cùng một lệnh bằng một khóa chống trùng và cho phép tra lại trạng thái trước khi gửi tiếp.
