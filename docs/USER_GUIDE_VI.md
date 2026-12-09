# Hướng dẫn sử dụng Content Hunter

## Đăng nhập và kết nối Facebook

1. Đăng nhập bằng tài khoản quản trị. Tài khoản đăng ký đầu tiên được cấp vai trò admin theo logic hiện có; không dùng mật khẩu mặc định.
2. Mở **Cài đặt Facebook** và chọn **Kết nối tài khoản Facebook**.
3. Chấp thuận các quyền Meta yêu cầu. Quay lại trang Vercel, kiểm tra từng quyền và chọn Page mà tài khoản có thể quản lý.
4. Chỉ chọn Page có trạng thái kết nối và có tác vụ Meta phù hợp. Nếu không thấy Page, kiểm tra quyền `pages_show_list` trong Meta và kết nối lại.

## Tạo nguồn Page

1. Tạo nguồn Facebook Page bằng URL Page. Với dạng `profile.php?id=...`, hệ thống chỉ điền ID nguồn sau khi Meta trả về cùng Page ID và Page token đọc được feed.
2. Nếu Meta không trả Page, thiếu `pages_read_engagement`, hoặc Graph API từ chối feed, nguồn vẫn ở **Chờ cấp quyền** và có lý do. Không tự nhập ID để ép nguồn thành đã kết nối.
3. Có thể yêu cầu quét thủ công. Hệ thống chỉ lấy dữ liệu API được cấp quyền; không scrape và không tái sử dụng media gốc.

## Duyệt và lên lịch

- Xem nội dung trong thư viện, biên tập, gửi duyệt và duyệt bài theo các quyền hiện tại.
- Chọn Page đích và thời gian trong lịch đăng. Các bài chưa được duyệt không thể xuất bản.
- Lịch sử đăng hiển thị trạng thái, lỗi và thao tác đối soát khi kết quả Meta không xác định.

## Giới hạn hiện tại

- AI viết/phân tích chưa được triển khai.
- Đăng video chưa được hỗ trợ.
- Xuất bản thật mặc định bị tắt; cần Meta App Review/quyền phù hợp và một Page thử nghiệm được ủy quyền trước khi quản trị viên bật.
- Thu thập Page công khai ngoài danh sách Page được quản lý đang chờ PPCA; không bật cấu hình PPCA nếu Meta chưa phê duyệt.
- Quản lý thành viên và phân quyền hiện chưa đáp ứng đầy đủ các vai trò SaaS.
