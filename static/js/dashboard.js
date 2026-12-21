/* dashboard.js - Interactive modal & transaction helpers */

function populateEditTransactionModal(btn) {
  const ds = btn.dataset;
  document.getElementById("edit_txn_id").value = ds.id || "";
  document.getElementById("edit_amount").value = ds.amount || "";
  document.getElementById("edit_type").value = ds.type || "debit";
  document.getElementById("edit_merchant").value = ds.merchant || "";
  document.getElementById("edit_description").value = ds.description || "";
  document.getElementById("edit_category").value = ds.category || "Others";
  document.getElementById("edit_method").value = ds.method || "UPI (Unknown)";
  document.getElementById("edit_account_id").value = ds.accountId || "";
  document.getElementById("edit_transfer_account_id").value = ds.transferAccountId || "";
  document.getElementById("edit_date").value = ds.date || "";
  document.getElementById("edit_reference").value = ds.reference || "";
  document.getElementById("edit_status").value = ds.status || "completed";

  toggleTransferField("edit_type", "edit_transfer_group");
  openModal("editTxnModal");
}

function showTransactionDetails(btn) {
  const ds = btn.dataset;
  document.getElementById("detail_id").textContent = "#" + (ds.id || "");
  document.getElementById("detail_merchant").textContent = ds.merchant || "-";
  document.getElementById("detail_amount").textContent = "₹" + (ds.amount || "0.00");
  document.getElementById("detail_type").textContent = (ds.type || "").toUpperCase();
  document.getElementById("detail_category").textContent = ds.category || "-";
  document.getElementById("detail_method").textContent = ds.method || "-";
  document.getElementById("detail_account").textContent = ds.accountName || "Unassigned";
  document.getElementById("detail_date").textContent = ds.dateDisplay || "-";
  document.getElementById("detail_reference").textContent = ds.reference || "N/A";
  document.getElementById("detail_source").textContent = ds.source || "manual";
  document.getElementById("detail_status").textContent = ds.status || "completed";
  document.getElementById("detail_description").textContent = ds.description || "No description";
  openModal("detailTxnModal");
}

function toggleTransferField(selectId, groupId) {
  const sel = document.getElementById(selectId);
  const grp = document.getElementById(groupId);
  if (!sel || !grp) return;
  grp.style.display = sel.value === "transfer" ? "flex" : "none";
}

window.populateEditTransactionModal = populateEditTransactionModal;
window.showTransactionDetails = showTransactionDetails;
window.toggleTransferField = toggleTransferField;
