module top (clk, i0, i1, i2, o0, o1, o2, o3, o4, o5, o6);
  input clk, i0, i1, i2;
  output o0, o1, o2, o3, o4, o5, o6;
  wire [7:0] base0; assign base0 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wi2c_bb0_in; assign wi2c_bb0_in = base0 ^ {8{i0}};
  wire i2c_bb0_scl, i2c_bb0_sda; wire [7:0] i2c_bb0_q; i2c_bb i2c_bb0 (.clk(clk), .d(wi2c_bb0_in), .go(i0), .sdai(i1), .scl(i2c_bb0_scl), .sdao(i2c_bb0_sda), .q(i2c_bb0_q));
  wire [7:0] i2c_bb0_n; assign i2c_bb0_n = i2c_bb0_q;
  wire [7:0] wspi_m0_in; assign wspi_m0_in = i2c_bb0_n ^ {8{i1}};
  wire spi_m0_s, spi_m0_m, spi_m0_c; wire [7:0] spi_m0_q; spi_m spi_m0 (.clk(clk), .d(wspi_m0_in), .go(i1), .miso(i0), .sck(spi_m0_s), .mosi(spi_m0_m), .cs(spi_m0_c), .q(spi_m0_q));
  wire [7:0] spi_m0_n; assign spi_m0_n = spi_m0_q;
  wire [7:0] wuart_tx0_in; assign wuart_tx0_in = spi_m0_n ^ {8{i2}};
  wire uart_tx0_o, uart_tx0_b; uart_tx #(.DIV(4)) uart_tx0 (.clk(clk), .d(wuart_tx0_in), .go(i2), .tx(uart_tx0_o), .busy(uart_tx0_b));
  wire [7:0] uart_tx0_n; assign uart_tx0_n = {uart_tx0_o,uart_tx0_b,wuart_tx0_in[5:0]};
  assign o0 = i2c_bb0_scl;
  assign o1 = i2c_bb0_sda;
  assign o2 = spi_m0_s;
  assign o3 = spi_m0_m;
  assign o4 = spi_m0_c;
  assign o5 = uart_tx0_o;
  assign o6 = uart_tx0_b;
endmodule

module i2c_bb (input clk, input [7:0] d, input go, input sdai, output reg scl, output reg sdao, output reg [7:0] q);
  reg [5:0] c = 0; reg [3:0] n = 0; reg [1:0] s = 0; reg [7:0] sh = 0;
  always @(posedge clk) begin
    c <= c + 1;
    if (c == 0) case (s)
      0: begin scl <= 1; sdao <= 1; if (go) begin sh <= d; n <= 0; s <= 1; end end
      1: begin sdao <= 0; s <= 2; end
      2: begin scl <= 0; sdao <= sh[7]; s <= 3; end
      3: begin scl <= 1; sh <= {sh[6:0], sdai}; n <= n + 1; s <= (n == 7) ? 0 : 2; if (n == 7) q <= {sh[6:0], sdai}; end
    endcase
  end
endmodule

module spi_m (input clk, input [7:0] d, input go, input miso, output reg sck, output reg mosi, output reg cs, output reg [7:0] q);
  reg [3:0] n = 0; reg [7:0] sh = 0; reg [2:0] dv = 0; reg run = 0;
  always @(posedge clk) begin
    dv <= dv + 1;
    if (!run) begin cs <= 1; sck <= 0; if (go) begin run <= 1; sh <= d; n <= 0; cs <= 0; end end
    else if (dv == 7) begin sck <= ~sck; if (!sck) begin mosi <= sh[7]; end else begin sh <= {sh[6:0], miso}; n <= n + 1; if (n == 7) begin run <= 0; q <= {sh[6:0], miso}; end end end
  end
endmodule

module uart_tx #(parameter DIV = 8) (input clk, input [7:0] d, input go, output reg tx, output reg busy);
  reg [15:0] cnt = 0; reg [3:0] n = 0; reg [9:0] sh = 10'h3ff;
  always @(posedge clk) begin
    if (!busy) begin tx <= 1; if (go) begin sh <= {1'b1, d, 1'b0}; busy <= 1; n <= 0; cnt <= 0; end end
    else if (cnt == DIV - 1) begin cnt <= 0; tx <= sh[0]; sh <= {1'b1, sh[9:1]}; n <= n + 1; if (n == 10) busy <= 0; end
    else cnt <= cnt + 1;
  end
endmodule
