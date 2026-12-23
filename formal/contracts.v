// Two adjacent states. At step 1 the RTL registers are arbitrary.
// Each implication is checked at step 2 under the stated local contract.
module fifo_contract(input clk, flush, request_put, request_pop, output ok);
    wire [3:0] count;
    wire put = request_put && count < 8;
    wire pop = request_pop && count != 0;
    sequencer_fifo f(.clk(clk), .reset(1'b0), .flush(flush), .put(put), .pop(pop),
                     .data(8'b0), .count(count), .head(), .next_count());
    reg [4:0] expected;
    reg legal;
    always @(posedge clk) begin
        legal <= count <= 8;
        expected <= flush ? 5'd0 : ({1'b0, count} + put - pop);
    end
    assign ok = !legal || (count <= 8 && {1'b0, count} == expected);
endmodule

module engine_contract(input clk, clear_exec, run, tx_empty, rx_full,
                       input [15:0] word, input [11:0] levels, history,
                       input [7:0] od, tx_head, input [1:0] cfg, output ok);
    wire [6:0] pc;
    wire [7:0] data, oe;
    wire [3:0] o;
    wire fatal, push, pull, halt;
    sequencer_engine e(.clk(clk), .reset(1'b0), .clear_exec(clear_exec),
        .run(run), .word(word), .levels(levels), .history(history),
        .od(od), .tx_head(tx_head), .cfg(cfg), .tx_empty(tx_empty), .rx_full(rx_full),
        .pc(pc), .p_data(data), .p_oe(oe), .r(), .o(o), .pull(pull), .push(push),
        .halt(halt), .fatal(fatal), .error_bits());
    reg release_pins, no_step, branch_always, nop, clear;
    reg [6:0] last_pc, destination;
    reg [7:0] check_mask;
    always @(posedge clk) begin
        clear <= clear_exec;
        release_pins <= clear_exec || fatal;
        no_step <= !clear_exec && (!run || halt || fatal);
        branch_always <= run && !clear_exec && word[15:7] == 9'h0c0;
        nop <= run && !clear_exec && word == 16'h0001;
        destination <= word[6:0];
        last_pc <= pc;
        // On each OD pin which was safe before the edge, preserve safety
        // under the mask applied to that instruction.
        check_mask <= od & ~(oe & data);
    end
    assign ok = (!release_pins || {data,oe,o} == 20'b0) &&
                (!clear || pc == 0) &&
                (!no_step || pc == last_pc) &&
                (!branch_always || pc == destination) &&
                (!nop || pc == last_pc + 7'd1) &&
                ((data & oe & check_mask) == 0) &&
                (!push || (run && !rx_full)) &&
                (!pull || (run && !tx_empty));
endmodule
