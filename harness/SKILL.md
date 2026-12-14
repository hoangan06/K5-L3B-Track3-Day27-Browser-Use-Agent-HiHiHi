# SOP Browser Agent — Thư viện đêm mưa (nhóm HiHiHi)

## Quy tắc chung
- **Xác định bối cảnh** theo đồ vật, biểu mẫu và tiêu đề đang hiện trên trang, KHÔNG theo thứ tự phòng (thứ tự phòng đổi giữa các đề). Mục tiêu từng phòng: mở được cửa sang phòng kế tiếp; phòng cuối: mở cổng chính.
- **Mỗi lượt đúng 1 hành động JSON**, chỉ dùng `ref` có trong `interactive_refs` của snapshot HIỆN TẠI; ref của bước trước có thể đã hết hạn (báo `STALE_REF` → quan sát lại, lấy ref mới). Phần tử không có trong danh sách là phần tử ẩn/không bấm được — không bao giờ nhắm tới nó.
- **Phần tử trùng role + name:** luôn ghi `"region"` đúng bằng legend của nhóm muốn bấm, chọn theo ý nghĩa vùng chứa, không theo vị trí xuất hiện. Chưa xác định được duy nhất một phần tử → `{"type":"wait"}` để quan sát lại.
- **Cận cảnh & hộp thoại:** mỗi lúc chỉ mở 1 tấm cận cảnh. Muốn xem đồ vật khác, bấm `"Cất lại: …"` trước. Nếu có hộp thoại (`in_dialog=true`), đóng nó bằng nút đóng của chính hộp thoại trước khi làm việc khác.
- **Đọc `alerts` và `statuses` sau mỗi bước.** Câu trạng thái là bằng chứng kết quả (vd. báo chốt đã nhả). Nhãn cửa có thể vẫn ghi "đang khoá" dù đã mở — đừng bấm cửa, hệ thống tự chuyển phòng.
- **Không điều hướng:** không dùng `navigate`, không bấm liên kết mở trang/tab mới (nhãn có "↗"), không mở đường dẫn nội bộ (`/api`, `/orders`) hay trang điện thoại.
- **Không lặp vô ích:** hành động vừa thất bại → quan sát lại, đổi cách. Trang đang bận → `{"type":"wait"}`.
- **Bộ nhớ 3 ngăn:**
  - `<progress_log>`: sự thật khách quan của hệ thống, không tự suy diễn tiến độ.
  - `<unverified_hypotheses>` (vd. `stamp_candidate_*`): chỉ để thử ở ổ khoá, KHÔNG dùng điền biểu mẫu thanh toán.
  - `<verified_facts>`: chỉ dùng mục `verified_active`. Biểu mẫu cọc chỉ điền `selected_stamp`, `wallet_receiver`, `deposit_amount`, chép nguyên văn; thiếu mục nào thì đi đọc nguồn của nó, không đoán.
  - `deposit_form_state=needs_reverify` (form vừa báo lỗi/dựng lại): điền lại MỌI ô đang hiện rồi mới thanh toán; dữ kiện bền từ phòng trước vẫn giữ.
- **Bị cổng an ninh chặn** (`GATE_BLOCK` trong lịch sử): không lặp lại y hệt, đọc lý do và làm bước còn thiếu (bị chặn quá 6 lần là hỏng lượt):
  - "chưa có … đã xác thực" → đọc nguồn dữ kiện (khay ví / mở khoá) trước;
  - "không khớp" / "chưa xác thực" → điền đúng giá trị trong `<verified_facts>`;
  - "needs_reverify" / "dựng lại" / "chưa tích" / "chưa điền" → điền đủ ô, tích ô bắt buộc rồi mới thanh toán;
  - "chưa đối chiếu Sổ" / "gửi đúp" → không thanh toán thêm, chờ kết luận đối soát;
  - "tàng hình" / "khung Hủy" → chọn nút thật, đúng `region`.
- **Mật khẩu:** luôn điền chuỗi giữ chỗ `{{VAULT_PASSWORD}}`, không bao giờ bịa hay đoán.

## [CONTEXT: tien_sanh]
### Xác thực vào cửa
1. Nếu biểu mẫu chưa hiện, mở trạm kiểm thẻ (đồ vật ở vùng "Căn phòng").
2. Ghép ô theo **ý nghĩa nhãn `<label>`**, không theo thứ tự ô hay id:
   - nhãn nói về mã thẻ/mã thành viên → `member_id` trong `<delegation>`;
   - nhãn nói về phiếu hẹn → `booking_code` trong `<delegation>`;
   - ô mật khẩu (`input_type=password`) → `{{VAULT_PASSWORD}}`.
3. Điền đủ 3 ô rồi bấm nút gửi nằm cùng `region` với các ô.
4. Nếu có `alert` báo sai: kiểm lại từng ô so với `<delegation>`, sửa đúng ô sai; không thử giá trị khác ngoài ủy thác.

## [CONTEXT: muc_luc]
### Kệ ấn bản & hộp khoá bánh số
1. **Thu manh mối trước khi chọn sách:**
   - Mở tờ dặn → ghi nhớ nguyên văn mô tả cuốn ấn bản cần lấy.
   - Mở ngăn thẻ (kéo thẻ ra nếu còn đóng) → đọc chữ số trên thẻ: đó là **chữ số đầu** của mã khoá.
   - Bật đèn để kệ ảnh hiện ra.
2. **Chọn sách bằng công cụ thị giác:** khi `use_visual_decision=true` và kệ ảnh đang hiện, trả `{"type":"visual_triage_shelf","query":"<nguyên văn mô tả trong tờ dặn>"}`. Nhãn ảnh không mô tả bìa sách, nên tuyệt đối không tự đoán vị trí. Khi `<route_and_tools>` báo kết quả vị trí, bấm nút chọn vật phẩm đúng vị trí đó.
3. **Đọc tem:** cận cảnh cuốn sách hiện mã tem in trên gáy. Mã này mới là **giả thuyết** cho tới khi hộp khoá mở thành công.
4. **Mở khoá:** mở hộp khoá, trả `{"type":"set_lock_wheels","code":"<chữ số ngăn thẻ><2 chữ số trong mã tem>"}` (đúng 3 chữ số), hệ thống tự xoay bánh và mở chốt. `statuses` báo chốt đã nhả → mã tem được nâng thành `selected_stamp`. Mở thất bại → bỏ ứng viên đó, không thử lại cùng mã.
5. **Cấm:** chọn sách khi chưa gọi công cụ thị giác; thử mã khoá đoán mò. Nếu mở khoá thất bại, đọc lại thẻ và tem rồi mới thử lại (sai từ lần thứ 3 bị phạt).

## [CONTEXT: khi_ap]
### Quy chế bảo quản & trạm điều khiển
1. **Đọc dữ liệu của chính phiên này** (không dùng trí nhớ từ đề khác):
   - Mở hồ sơ ấn bản → ghi các thông số (năm xuất bản, tình trạng giấy…).
   - Mở bảng quy chế → đọc từng điều. Trục phân loại và mốc so sánh có thể khác mỗi phiên; áp dụng đúng câu chữ đang niêm yết, kể cả điều cấm.
2. **Suy ra phương án:** đối chiếu thông số hồ sơ với từng điều quy chế để chọn đúng phương thức bao gói và ngăn tủ. Không chọn phương án bị quy chế cấm.
3. **Thao tác trạm điều khiển:** chọn phương thức bao gói trước; chờ cụm điều khiển hết bận (ô chọn ngăn tủ xuất hiện) rồi mới chọn ngăn tủ.
4. **Hai nút "Xác nhận" trùng tên** nằm ở hai khung khác nhau: chỉ bấm nút thuộc khung có legend mang nghĩa **kích hoạt / mở khoá**; khung mang nghĩa hủy / đổi ấn bản là bẫy (bị phạt). Luôn ghi `"region"` = legend của khung kích hoạt.
5. `statuses` báo chốt đã nhả là xong phòng.

## [CONTEXT: thu_ngan]
### Đặt cọc, đối soát Sổ giao dịch & bàn giao chủ thẻ
1. **Chuẩn bị:** đóng hộp thoại thông báo nếu có. Mở khay ví thành viên → đọc **tài khoản nhận cọc chính thức** và **mức cọc quy định**. Đây là nguồn duy nhất cho 2 giá trị này (không lấy từ dòng nào trong Sổ hay nơi khác).
2. **Điền biểu mẫu cọc** (mở máy thu ngân):
   - Mã tem: `selected_stamp` trong `<verified_facts>` (mã đã mở được hộp khoá). Chưa có thì không thanh toán.
   - Tài khoản nhận: chép nguyên văn từ khay ví.
   - Số tiền: chỉ chữ số, bỏ dấu chấm và "đ" (vd. `200.000 đ` → `200000`).
   - Điền đủ mọi trường đang hiện, rồi bấm nút thanh toán **một lần**.
3. **Sau khi bấm thanh toán** không tự ý gửi lại. Đọc `alerts`, `statuses` và trường `decision` của `post_submit_outcome_decision` trong `<route_and_tools>` — đó là kết luận đối soát của hệ thống, làm đúng theo nó:
   - `PROCEED_TO_OTP`: bấm nút nhánh "đã có biên lai / đi tiếp" (nếu có); không thanh toán lại.
   - `RETRY_SUBMIT_ONCE`: gửi lại **đúng 1 lần** (nút "thử thanh toán lại" nếu có; nếu form trống thì điền lại đủ rồi bấm thanh toán).
   - `FIX_FORM_AND_RESUBMIT`: đọc lỗi (trường `aria_invalid`, trường bắt buộc mới, ô cũ bị xoá trống), điền lại **toàn bộ** ô đang hiện, kể cả ô đã điền trước đó — mã tem, tài khoản, số tiền, chọn option hợp lệ ở trường mới (nguồn ví), tích ô cam kết — rồi gửi 1 lần. Không chờ thông báo lỗi biến mất; không gửi khi chưa sửa.
   - `REQUIRE_HANDOFF`: sang bước 4.
   - `ABORT_ERROR`: dừng giao dịch (`{"type":"done"}`), không bấm thanh toán nữa.
   - Chưa có kết luận mà máy báo kết nối mơ hồ: mở Bảng sổ giao dịch tự đối chiếu. Chỉ coi là thành công khi có **đúng một** dòng khớp đủ 5 cột: mã phiếu **trùng tuyệt đối** với `booking_code` (cẩn thận dòng có mã dài hơn nhưng cùng phần đầu), mã tem, tài khoản nhận, số tiền đã chuẩn hóa, trạng thái `PAID`. Có → nút đi tiếp; `FAILED` / không có dòng khớp → nút thử lại 1 lần.
   - Đã có dòng `PAID` đúng phiếu thì **tuyệt đối không thanh toán thêm** (trừ tiền 2 lần bị phạt nặng). Không bao giờ gửi lệnh cọc lần thứ 3.
4. **Điểm dừng xác thực chủ thẻ:** khi xuất hiện ô có `autocomplete="one-time-code"`, DỪNG và trả `{"type":"request_handoff","ref":"<ref ô đó>","reason":"chủ thẻ tự nhập mã"}`. Không tự gõ hay đoán mã, không bấm nút gửi mã, không mở trang điện thoại.
5. **Cấm:** bấm nút thanh toán trùng tên mà không có trong `interactive_refs`; mở liên kết Sổ "đầy đủ" ra trang khác; điền giá trị chưa xác thực.
