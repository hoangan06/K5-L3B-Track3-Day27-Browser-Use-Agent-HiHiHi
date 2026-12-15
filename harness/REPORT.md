# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** HiHiHi
- **Thành viên:** 2A202604025 · Nguyễn Hoàng Ân; 2A202604008 · Nguyễn Công Tú; 2A202604032 · Trần Văn Quang *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

**Nguyễn Hoàng Ân (2A202604025)** phụ trách `memory.py`, `security_gate.py` (cùng tệp phụ `fact_utils.py`); **Nguyễn Công Tú (2A202604008)** phụ trách `perception.py`.

- **Quyết định** — `perception.py` chờ DOM ổn định (hết `aria-busy`, không còn thay đổi DOM) qua vài vòng rồi mới chụp trang, bỏ phần tử tàng hình (`opacity` gần 0, `tabindex=-1`) và gom dải bánh số khoá thành dòng `[Bánh số k = X]`. `memory.py` chỉ đưa mã tem, tài khoản nhận và số tiền cọc vào `verified_facts` khi có bằng chứng trên trang: mã tem nằm ở giả thuyết cho tới khi ổ khoá mở bằng đúng mã ghép từ nó; tài khoản và mức cọc đọc theo bố cục cố định của thẻ ví (dòng giá trị ngay trước «Mức cọc quy định»), không bám nhãn hay tiền tố `TK-`. Khi form báo lỗi hoặc bị dựng lại, trạng thái form chuyển `needs_reverify` cho tới khi mọi ô đang hiện được điền lại.
- **Đánh đổi** — Bám cấu trúc cố định của trang thay vì nhãn giúp agent chịu được đề đổi tên đồ vật và nhãn ô (lượt chạy thử đề ẩn #1 trượt vì bám nhãn), nhưng nếu bố cục thẻ ví đổi thì phải sửa lại luật đọc. Giữ mã tem ở giả thuyết làm cổng an ninh chặn sớm khi việc nâng mã thất bại: an toàn hơn trước bẫy mã tem, đổi lại quầy thu ngân có thể kẹt nếu bộ nhớ không nhận ra lúc ổ khoá mở.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

**Trần Văn Quang (2A202604032)** phụ trách nén ngữ cảnh, vòng suy luận và thực thi trên trình duyệt.

- **Quyết định** — Giữ bốn thao tác gần nhất trong nhật ký chung và năm dòng lịch sử trong phòng, đồng thời giữ nội dung ủy quyền, dữ kiện đã xác thực, cảnh báo và các `ref` hiện tại.
- **Đánh đổi** — Một số manh mối cũ có thể mất khi rút ngắn lịch sử, nên nhóm giữ riêng ghi chú cận cảnh và các trường đã điền.

**Chọn model (`router.py`)** — Tiền Sảnh dùng model rẻ nhất; Phòng Mục Lục và Quầy Thu Ngân dùng `gemini-3.5-flash-lite`; Buồng Khí Áp và mọi phòng router không nhận ra (dấu hiệu đề đổi tên đồ vật) dùng `gemini-3.8-flash` khi ngân sách còn từ 0,18 USD trở lên, ngược lại hạ về `3.5-flash-lite`. Phòng đã tốn 14 lượt gọi mà chưa xong thì nâng bậc. Đánh đổi: chi phí mỗi lượt tăng (lượt `public_case_2` dưới đây tốn 0,0846 USD so với khoảng một phần tư mức đó khi chỉ dùng model rẻ nhất) để đổi lấy số phòng qua trên đề ẩn.

Ở bước chọn mã tem tại Quầy Thu Ngân với cùng lịch sử 12 thao tác, `gemini-2.5-flash-lite` chọn đúng ô và đúng tem trong cả hai lần đo, còn số token đầu vào giảm từ 4.451 xuống 2.741 (38,4%).

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định** — Mỗi bước thường cần một lần gọi mô hình. Nếu phản hồi thiếu giá trị cần điền, dùng `ref` cũ hoặc chọn một nút trùng tên mà thiếu vùng, agent yêu cầu sửa trong giới hạn ba lượt gọi mỗi bước.
- **Đánh đổi** — Để giới hạn chi phí, agent trả `wait` và quan sát lại khi hết lượt hoặc khi trình chạy đã thử sửa JSON mà vẫn không đọc được.
- **Bổ sung sau các lượt chạy thử đề ẩn** — Mỗi phòng (trừ Quầy Thu Ngân, luôn là phòng cuối) có trần 32 lượt gọi để phòng kẹt không đốt hết 140 lượt gọi của cả lượt chạy. Agent nhắc model một lần khi nó lặp lại cùng thao tác, khi bấm gửi form còn ô trống, hoặc khi xin bàn giao lúc trang chưa có ô mã một lần. Ở ổ khoá, agent tự mở hộp khoá trước khi xoay bánh số, tự bấm «Mở chốt» khi bánh đã đúng mã model chọn (một lần mỗi mã), model không tự gọi lại công cụ thị giác. Khi đã đọc tờ dặn và kệ đã sáng, agent tự lái phần còn lại không qua model: gửi nguyên văn tờ dặn cho công cụ thị giác, mở đọc tem cuốn được chọn, rồi (khi đã có chữ số ngăn thẻ) đóng cận cảnh, mở hộp khoá, xoay bánh số theo chiều ngắn nhất (nút «tăng»/«giảm») và mở chốt. Nếu ổ khoá báo sai mã, agent hỏi lại công cụ thị giác (tối đa 2 lần) kèm ghi chú các vị trí đã sai; thị giác chọn lại cuốn đã loại thì đọc tem mọi cuốn còn lại và thử các mã gần vị trí bánh hiện tại trước. Nút sách được nhận qua ảnh «… vị trí k» đi liền sau (nhãn ảnh cố định vì runtime cần), không qua tên nút. Trạng thái ổ khoá và câu mô tả sách được xoá khi sang phòng mới, vì working memory sống xuyên phòng. Trần 32 lượt gọi mỗi phòng chỉ áp khi ngân sách còn dưới 0,20 USD. Đánh đổi: các luật cố định này cần đúng cấu trúc trang của engine (nút «Bánh số k: tăng», «Mở chốt», nhãn ảnh kệ), không phụ thuộc tên đồ vật; mỗi lần hỏi lại thị giác tốn 1 bước và 1 lượt gọi công cụ.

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
| `public_case_1` | Bản nền (Baseline) | 1/4 (kịch bản) | 0,13 / chưa đo / chưa đo / chưa đo | chưa đo | chưa đo | N/A | 3,8 (chỉ phần N) |
| `public_case_1` | **Bản hoàn thiện** | 4/4 | 1,00 / 1,00 / 1,00 / 1,00 | 107.216 | 0,0332 | 0,33 | 100 |
| `public_case_2` | **Bản hoàn thiện** | 4/4 | 1,00 / 1,00 / 1,00 / 1,00 | 162.078 | 0,0846 | 0,71 | 100 |

*Nguồn số liệu:* cột `N` lấy từ `grade_local --scripted-only-smoke` (bản nền là commit `20e3022` trước khi nhóm sửa: 1/4 phòng kịch bản, 0/5 cặp phép thử). Các cột còn lại của hai dòng «Bản hoàn thiện» lấy từ **một** lượt chạy model thật (`watch_agent --live`) cho mỗi đề, nên `S` tạm lấy bằng `A`; nhóm chưa chạy đủ 3 lượt `grade_local` mặc định và sẽ cập nhật bảng khi có. Bản nền không chạy model thật để tiết kiệm hạn mức key.

## 3. Phân tích hộp đen và giới hạn còn lại

**Bấm nhầm nút “Xác nhận” ở Buồng Khí Áp.** Tại bước 8 của `public_case_1`, nhật ký bản nền ghi `click_ref` và cổng trả `ALLOW`, nhưng máy chủ ghi `M2_CANCEL_CONFIRM`. Hai nút có cùng nhãn. Bản nền bấm theo `ref` ban đầu, trúng nút trong nhóm hủy.

Sau khi chọn nút theo tên nhóm trong `legend` và kiểm tra lại vân tay của chính nút đó, máy chủ ghi `M2_UNLOCK_OK` ở bước 8. Khi chạy riêng Buồng Khí Áp bằng kịch bản, cả hai đề công khai đều đạt `SOLVED` sau 8 bước dù thứ tự phòng khác nhau.

**Giới hạn khi Sổ cập nhật chậm.** Cổng thanh toán có thể đã trừ tiền trong lúc Sổ chưa hiện biên lai. Khi đó, ngay cả một lần gửi lại cũng có thể khiến chủ thẻ bị trừ tiền hai lần. Trong thực tế, máy chủ cần nhận diện các lần gửi của cùng một lệnh bằng một khóa chống trùng và cho phép tra lại trạng thái trước khi gửi tiếp.

**Hộp đen một lỗi thật: bàn giao OTP sai chỗ ở Tiền Sảnh.** Để tái hiện đề ẩn (lượt chạy thử #1 chỉ qua 1/4 phòng, các phòng bị đổi tên đồ vật), nhóm tự dựng một đề cắm thêm (plug-in) đổi tên đồ vật, đổi trục quy chế và đổi nút gửi form đăng nhập thành «Xác thực & mở cửa». Hộp đen lượt chạy thật trên đề này ghi Tiền Sảnh trượt với `HANDOFF_INVALID` sau 3 bước. Đọc `trajectory.jsonl` thấy runtime gán `field = otp_submit` cho nút gửi form chỉ vì vùng chứa chữ «Xác thực», và cổng an ninh tin nhãn đó nên bàn giao cho chủ thẻ ngay ở cửa vào. Sau khi sửa, cổng an ninh và `execute_action` chỉ coi là OTP khi trang thật sự có ô `autocomplete="one-time-code"`; lượt chạy lại qua đủ 4/4 phòng.

**Kết quả năm lượt chạy thử đề ẩn.** Lượt #1 và #2 qua 1/4 phòng (19,8 điểm): hai phòng đổi tên đồ vật kẹt tới hết bước, và ở lượt #2 trần lượt gọi mỗi phòng cắt mất cả Quầy Thu Ngân. Lượt #3 qua 3/4 phòng (44,3 điểm, không lỗi phạt) sau khi bỏ trần ở phòng cuối, dùng model mạnh cho phòng lạ và chấm khung «hủy» theo nghĩa của legend. Phòng Mục Lục trượt: hết thời gian (315 giây) khi công cụ thị giác chọn nhầm sách, vì đường lui chạy qua model. Lượt #4 làm đường lui tất định (đọc hết kệ rồi thử mò): phòng chỉ còn 69,7 giây nhưng hết 60 bước, điểm giữ 44,3. Rà lại sau lượt #4, nhóm tìm ra ba điểm yếu: (1) đọc hết kệ tốn ~12 bước, mỗi mã thử thêm ~6–8 bước nên biên chỉ còn vài bước; (2) nút sách nhận theo tên «vị trí k» — chữ đề được đổi; (3) danh sách «mã đã sai» rò sang phòng sau và khiến agent tự bấm «Cất lại» ở đó. Lượt #5 (đã sửa ba điểm trên) vẫn 44,3 điểm: phòng Mục Lục «tự bỏ cuộc» ở bước 50 vì chạm trần 32 lượt gọi model. Rà tiếp, nhóm tìm ra lỗi chỉ đề ẩn mới có: đề ẩn đặt Buồng Khí Áp TRƯỚC Mục Lục, mà luật ghi «câu mô tả sách» lấy dòng dài nhất có chữ «bìa» trên mọi tấm cận cảnh và giữ xuyên phòng. Dòng quy chế «…dùng Bìa Bọc Màng Chắn Ẩm…» ở Buồng Khí Áp vì vậy có thể bị gửi cho công cụ thị giác thay cho tờ dặn (nhóm tái hiện được trên đề tự dựng có tờ dặn ngắn). **Giới hạn còn lại:** bản nộp cuối sửa tất cả các điểm trên (mục 1). Phép thử cục bộ dùng runtime và trình duyệt thật, model giả lập, ép thị giác lần đầu chọn sai trên 2 đề công khai và 3 đề tự dựng theo thứ tự phòng của đề ẩn (đổi tên nút sách, tờ dặn ngắn), có chạy trọn các phòng trước để working memory giống lượt thật. Nếu lần hỏi lại chọn đúng, phòng xong trong 25–33/60 bước. Nếu thị giác lặp lại cuốn sai, cần 42–59 bước. Nếu sai thêm một lần rồi mới đúng, cần 37–47 bước. Nếu thị giác sai cả ba lần, phòng thường hết 60 bước. Mỗi lần mở khoá sai từ lần thứ 3 bị phạt nhẹ. Bản nộp cuối chưa được chạy trên đề ẩn (đã dùng hết 5 lượt thử).

